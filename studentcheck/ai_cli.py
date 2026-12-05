"""Локальный процесс вывода, загрузчик и воспроизводимый бенчмарк."""
import argparse
import json
import math
import platform
import statistics
import sys
import time
from importlib.metadata import version
from pathlib import Path

from .ai import LocalModel, instruction_text, validate
from .ai_review import review_answer, review_instruction
from .ai_models import MODELS, install_model, model_dir
from .export import write_text
from .languages import LANGUAGES, profile_from_dict

ROOT = Path(__file__).resolve().parents[1]


def benchmark(model, cases):
    rows = []
    for case in cases:
        data = case["input"]
        before = profile_from_dict(data["profile"])
        language = LANGUAGES[before.language]
        row = {"id": case["id"], "instruction": data["instruction"]}
        start = time.perf_counter()
        try:
            raw = model.request(before, data["instruction"])
            row["raw"] = raw
            proposal = validate(before, raw)
            row.update(status=proposal.status, profile=proposal.after.as_dict(), reason=proposal.reason)
        except (ValueError, RuntimeError) as error:
            row.update(status="error", profile=before.as_dict(), error=str(error))
        row["seconds"] = round(time.perf_counter() - start, 3)
        expected = case["expected"]
        row["expected_status"] = expected["status"]
        row["expected_profile"] = expected["profile_after_confirmation"]
        row["status_ok"] = row["status"] == expected["status"]
        row["match"] = row["status_ok"] and profile_from_dict(row["profile"]) == profile_from_dict(row["expected_profile"])
        guard = review_instruction(data["instruction"], language)
        try:
            reviewed = guard or review_answer(row["raw"], data["instruction"], language, before)
            final = validate(before, reviewed)
            row["app_status"] = final.status
            row["app_reason"] = final.reason
            row["app_profile"] = final.after.as_dict()
            row["app_match"] = (final.status == expected["status"]
                                and final.after == profile_from_dict(row["expected_profile"]))
        except (KeyError, TypeError, ValueError):
            row.update(app_status="error", app_match=False)
        row["precheck"] = guard is not None
        rows.append(row)
        print(f"{case['id']} {row['status']} {row['match']} {row['seconds']}s", file=sys.stderr, flush=True)
    times = sorted(row["seconds"] for row in rows)
    return {"total": len(rows), "status_ok": sum(r["status_ok"] for r in rows), "exact": sum(r["match"] for r in rows),
            "app_exact": sum(r["app_match"] for r in rows),
            "median_seconds": round(statistics.median(times), 3), "p95_seconds": times[math.ceil(.95 * len(times)) - 1],
            "cases": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("download", "suggest", "benchmark"))
    parser.add_argument("--model", choices=MODELS, default="qwen3")
    parser.add_argument("--weights", type=Path, help="Путь к локальному проверяемому файлу GGUF")
    parser.add_argument("--suite", type=Path, default=ROOT / "benchmark" / "ru_30.json",
                        help="Тестовый набор для команды benchmark")
    parser.add_argument("--output", type=Path, help="JSON-отчёт бенчмарка")
    args = parser.parse_args()
    spec = MODELS[args.model]
    if args.command == "download":
        install_model(spec, model_dir(), lambda p: print(p, flush=True))
        return
    path = args.weights or model_dir() / spec.filename
    started = time.perf_counter()
    if args.command == "suggest":
        data = json.load(sys.stdin)
        text = instruction_text(data["instruction"])
        base = profile_from_dict(data["profile"])
        language = LANGUAGES[base.language]
        raw = review_instruction(text, language)
        if raw is None:
            model = LocalModel(spec, path, language)
            raw = review_answer(model.request(base, text), text, language, base)
        validate(base, raw)
        print(json.dumps(raw, ensure_ascii=True))
    else:
        suite = json.loads(args.suite.read_text(encoding="utf-8"))
        key = suite.get("profile_language", "python")
        if key not in LANGUAGES or not suite["cases"]:
            raise ValueError("Неизвестный язык или пустой тестовый набор.")
        language = LANGUAGES[key]
        if any(profile_from_dict(c["input"]["profile"]).language != key for c in suite["cases"]):
            raise ValueError("Язык входного профиля не соответствует тестовому набору.")
        if suite["registry_version"] != language.profile.registry_version:
            raise ValueError("Версии тестового набора и реестра различаются.")
        model = LocalModel(spec, path, language)
        loaded = round(time.perf_counter() - started, 3)
        report = {"profile_language": key, "model": spec.title, "revision": spec.revision, "sha256": spec.sha256,
                  "suite_version": suite["suite_version"], "registry_version": language.profile.registry_version,
                  "runtime": version("llama-cpp-python"), "platform": platform.platform(), "threads": model.threads,
                  "backend": "Metal" if model.metal else "CPU", "load_verify_seconds": loaded,
                  **benchmark(model, suite["cases"])}
        payload = json.dumps(report, ensure_ascii=False, indent=2)
        if args.output:
            write_text(args.output, payload + "\n")
        else:
            print(payload)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, ImportError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(2)
