import argparse
import json
from dataclasses import replace

from .registry import COMMUNITY, ALL
from .languages import LANGUAGES, PYTHON, for_path
from pathlib import Path

from .engine import analyze_path
from .export import html_report, load_profile, write_text



def main() -> int:
    parser = argparse.ArgumentParser(description="Статический анализ учебного кода Python и C++17.")
    parser.add_argument("path", nargs="?", help="исходный файл или папка")
    parser.add_argument("--language", choices=LANGUAGES, help="язык папки или реестра (по умолчанию python)")
    parser.add_argument("--max-params", type=int, default=None, metavar="N",
                        help="максимальное число параметров функции (по умолчанию 4)")
    parser.add_argument("--json", action="store_true", help="вывести структурированный отчёт")
    profiles = parser.add_mutually_exclusive_group()
    profiles.add_argument("--pep", action="store_true", help="профиль рекомендаций PEP 8 и PEP 257")
    profiles.add_argument("--list-rules", action="store_true", help="вывести каталог правил")
    profiles.add_argument("--full", action="store_true", help="включить все правила реестра")
    profiles.add_argument("--profile", type=Path, help="JSON-профиль из приложения")
    parser.add_argument("--html", type=Path, metavar="REPORT.html", help="сохранить HTML-отчёт")
    args = parser.parse_args()
    path = Path(args.path) if args.path else None
    inferred = for_path(path) if path and path.is_file() else None
    language = LANGUAGES[args.language] if args.language else (inferred or PYTHON)
    if args.list_rules:
        data = language.catalog()
        if args.json:
            print(json.dumps(data, ensure_ascii=False, indent=2))
        else:
            for rule in data["rules"]:
                print(f"{rule['id']}  {rule['title']} · {rule['basis']}")
                print(f"  {rule['scope']}")
        return 0
    if args.path is None:
        parser.error("Укажите файл или каталог.")
    if args.html and args.html.suffix.lower() != ".html":
        parser.error("Укажите имя отчёта с расширением .html.")
    try:
        profile = load_profile(args.profile) if args.profile else language.profile()
        if ((args.language and profile.language != args.language) or
                (inferred and inferred.key != profile.language)):
            parser.error("Языки профиля, файла или выбранного режима не совпадают.")
        if args.pep and profile.language != "python":
            parser.error("Профиль PEP применяется к Python.")
        if args.full or args.pep:
            profile = language.profile.preset(ALL if args.full else COMMUNITY)
        if args.max_params is not None:
            profile = replace(profile, max_params=args.max_params)
    except (OSError, ValueError) as err:
        parser.error(str(err))
    report = analyze_path(args.path, profile)
    if args.html:
        try:
            write_text(args.html, html_report(report))
        except OSError as err:
            parser.error(str(err))
    if args.json:
        print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
    else:
        for file in report.files:
            if file.parse_notice:
                print(f"{file.path}  {file.parse_notice}")
            for issue in file.findings:
                position = f":{issue.line}" if issue.line is not None else ""
                print(f"{file.path}{position}  {issue.code}  {issue.category}")
                print(f"  {issue.message}\n  {issue.hint}")
        for error in report.input_errors:
            print(f"Ошибка входных данных: {error}")
        print(f"Файлов: {len(report.files)}. Замечаний: {report.finding_count}.")
    return report.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
