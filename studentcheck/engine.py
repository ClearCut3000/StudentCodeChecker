import ast
from collections.abc import Callable
from concurrent.futures import CancelledError
import os
from pathlib import Path
import tokenize
import warnings

from .model import CppFileResult, FileResult, Finding, Profile, Report
from .rules import check_tree
from .cpp import CppProfile, analyze_cpp
from .languages import LANGUAGES, PYTHON, for_path

SKIP_DIRS = {".git", ".hg", ".svn", "__pycache__", ".venv", "venv"}


def analyze_source(source: str, path: str = "<текст>", profile: Profile | CppProfile | None = None) -> FileResult:
    """Разобрать текст и проверить его без импорта или исполнения."""
    if profile is None:
        profile = (for_path(path) or PYTHON).profile()
    if isinstance(profile, CppProfile):
        return analyze_cpp(source, path, path, profile)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            warnings.simplefilter("ignore", DeprecationWarning)
            tree = ast.parse(source, filename=path)
            # Например, return вне функции допускает построение AST, но не компиляцию.
            compile(tree, path, "exec", dont_inherit=True, optimize=0)
        return FileResult(path, check_tree(tree, profile, source))
    except SyntaxError as err:
        issue = Finding("SYN001", "Синтаксис", err.lineno, err.msg,
                        "Исправьте конструкцию и повторите проверку файла.")
    except (ValueError, RecursionError, OverflowError) as err:
        issue = Finding("IO001", "Обработка файла", None,
                        f"Разбор файла невозможен: {err}", "Проверьте исходный файл.")
    return FileResult(path, [issue])


def _read(path: Path, label: str, profile: Profile | CppProfile) -> FileResult:
    try:
        if isinstance(profile, CppProfile):
            return analyze_cpp(path.read_text(encoding="utf-8-sig"), path, label, profile)
        with tokenize.open(path) as stream:
            source = stream.read()
    except (OSError, SyntaxError, UnicodeError) as err:
        issue = Finding("IO001", "Чтение файла", None, f"Не удалось прочитать файл: {err}",
                        "Проверьте доступ к файлу и объявление его кодировки.")
        if isinstance(profile, CppProfile):
            return CppFileResult(label, [issue], "unavailable", profile.enabled)
        return FileResult(label, [issue])
    return analyze_source(source, label, profile)


def analyze_path(path: Path | str, profile: Profile | CppProfile | None = None, *,
                 cancelled: Callable[[], bool] | None = None) -> Report:
    def checkpoint() -> None:
        if cancelled is not None and cancelled():
            raise CancelledError()

    checkpoint()
    target = Path(path)
    if profile is None:
        profile = ((for_path(target) if target.is_file() else None) or PYTHON).profile()
    language = LANGUAGES[profile.language]
    report = Report(profile)
    if target.is_file() and language.matches(target):
        report.files.append(_read(target, target.name, profile))
        return report
    if not target.is_dir():
        report.input_errors.append(f"Нужен существующий файл {language.name} или каталог: {target}")
        return report

    def walk_error(err: OSError) -> None:
        report.input_errors.append(str(err))

    for directory, subdirs, names in os.walk(target, onerror=walk_error, followlinks=False):
        checkpoint()
        folder = Path(directory)
        if "pyvenv.cfg" in names:
            subdirs.clear()
            continue
        subdirs[:] = sorted(d for d in subdirs if d not in SKIP_DIRS and not (folder / d).is_symlink())
        for name in sorted(names):
            checkpoint()
            file = folder / name
            if language.matches(file) and not file.is_symlink() and file.is_file():
                report.files.append(_read(file, file.relative_to(target).as_posix(), profile))
    report.files.sort(key=lambda file: file.path)
    if not report.files and not report.input_errors:
        report.input_errors.append(f"В выбранной папке нет доступных для проверки файлов {language.name}.")
    return report
