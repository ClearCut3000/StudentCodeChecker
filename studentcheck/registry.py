"""Исполняемый реестр. Метаданные доступны и без загрузки Qt."""
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass
from types import MappingProxyType

from . import checks

REGISTRY_VERSION = "1.0"
PEP8 = "https://peps.python.org/pep-0008/"
PEP257 = "https://peps.python.org/pep-0257/#what-is-a-docstring"
STYLE, BUG, HEURISTIC = "Стиль", "Потенциальный баг", "Эвристика"
BASIC, COURSE, COMMUNITY, ALL = "basic", "course", "pep", "all"
PRESET_NAMES = {BASIC: "Базовый", COURSE: "Учебный", COMMUNITY: "Стиль Python · PEP 8 и 257", ALL: "Все правила"}


@dataclass(frozen=True)
class Limit:
    key: str
    label: str
    minimum: int
    default: int
    community_default: int | None = None


@dataclass(frozen=True)
class Rule:
    code: str
    title: str
    category: str
    basis: str
    url: str | None
    scope: str
    presets: tuple[str, ...]
    check: Callable[[checks.Context], Iterator[tuple[int, str, str]]]
    limit: Limit | None = None

    language: str = "python"
    requires_ast: bool = True

    def describe(self):
        return {"id": self.code, "title": self.title, "category": self.category, "language": self.language,
                "basis": self.basis, "url": self.url, "scope": self.scope,
                "presets": [*self.presets, ALL], "parameter": asdict(self.limit) if self.limit else None}


def build_registry(entries):
    catalog = {}
    for rule in entries:
        if rule.code in catalog:
            raise ValueError(f"Повтор идентификатора {rule.code}")
        catalog[rule.code] = rule
    return MappingProxyType(catalog)


REGISTRY = build_registry([
    Rule("STY001", "Имена функций", STYLE, "PEP 8", PEP8+"#function-and-variable-names",
         "Прописные буквы в ASCII-именах функций и методов. У подклассов учитывайте контракт API.",
         (BASIC, COURSE, COMMUNITY), checks.names),
    Rule("STY002", "Длина строки", STYLE, "PEP 8", PEP8+"#maximum-line-length",
         "Физические строки в символах, включая отступ. Профиль PEP использует 79, учебный — 100.",
         (COURSE, COMMUNITY), checks.line_length, Limit("max_line_length", "Символов в строке", 1, 100, 79)),
    Rule("STY003", "Документация функций", STYLE, "PEP 257", PEP257,
         "Непустая строка документации у функций непосредственно в теле модуля с именем без начального подчёркивания.",
         (COURSE, COMMUNITY), checks.docs),
    Rule("STY004", "Импорт модулей", STYLE, "PEP 8", PEP8+"#imports",
         "Несколько модулей в одном import. Форма from … import a, b допустима.",
         (COMMUNITY,), checks.imports),
    Rule("STY005", "Длина строки текста", STYLE, "PEP 8", PEP8+"#maximum-line-length",
         "Отдельные строки комментариев и строк документации. Встроенные комментарии относятся к строке кода.",
         (COMMUNITY,), checks.prose_length, Limit("max_prose_length", "Символов в тексте", 1, 72)),
    Rule("BUG001", "Изменяемый аргумент", BUG, "Семантика Python",
         "https://docs.python.org/3/tutorial/controlflow.html#default-argument-values",
         "Литералы и включения list, dict, set, а также прямые вызовы этих имён. При явном связывании имени где-либо в файле или import * проверка конструктора пропускается. Вложенные в кортеж коллекции и псевдонимы вне проверки.",
         (BASIC, COURSE), checks.mutable_defaults),
    Rule("BUG002", "Перехват всех исключений", BUG, "PEP 8", PEP8+"#programming-recommendations",
         "except без типа. Обработчики с журналированием или повторным raise требуют оценки намерения.",
         (COURSE, COMMUNITY), checks.bare_except),
    Rule("BUG003", "Сравнение без результата", BUG, "Практика статического анализа",
         "https://docs.astral.sh/ruff/rules/useless-comparison/",
         "Сравнение отдельной инструкцией в .py. Анализатор сообщает, что результат отбрасывается.",
         (COURSE,), checks.comparison),
    Rule("HEU001", "Число параметров", HEURISTIC, "Настройка преподавателя", None,
         "Каждый параметр учитывается один раз. У методов пропускается начальный self или cls, кроме явного @staticmethod.",
         (BASIC, COURSE), checks.arity, Limit("max_params", "Параметров", 0, 4)),
    Rule("HEU002", "Вложенность условий и циклов", HEURISTIC, "Настройка преподавателя", None,
         "Максимальная глубина if, for, async for и while в функции. Ветвь elif сохраняет уровень.",
         (COURSE,), checks.nesting, Limit("max_depth", "Уровней вложенности", 0, 3)),
])
LIMITS = {rule.limit.key: rule.limit for rule in REGISTRY.values() if rule.limit}
if len(LIMITS) != sum(r.limit is not None for r in REGISTRY.values()):
    raise ValueError("Повтор ключа параметра")


def preset_codes(name):
    if name not in PRESET_NAMES:
        raise ValueError(f"Неизвестный набор {name}")
    return tuple(code for code, rule in REGISTRY.items() if name == ALL or name in rule.presets)


def catalog():
    return {"registry_version": REGISTRY_VERSION, "rules": [r.describe() for r in REGISTRY.values()]}
