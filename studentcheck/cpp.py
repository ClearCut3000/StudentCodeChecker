"""Правила и профиль C++17. Загрузка нативного парсера отложена до анализа."""
from dataclasses import dataclass

from .profile import profile_fingerprint
from .registry import ALL, BASIC, BUG, HEURISTIC, STYLE, Limit, Rule, build_registry

CPP_VERSION = "1.1"
CORE = "https://isocpp.github.io/CppCoreGuidelines/CppCoreGuidelines"

# C++17 [lex.key], including alternative operator tokens [lex.digraph].
CPP17_KEYWORDS = frozenset("""
alignas alignof and and_eq asm auto bitand bitor bool break case catch char
char16_t char32_t class compl const constexpr const_cast continue decltype
default delete do double dynamic_cast else enum explicit export extern false
float for friend goto if inline int long mutable namespace new noexcept not
not_eq nullptr operator or or_eq private protected public register
reinterpret_cast return short signed sizeof static static_assert static_cast
struct switch template this thread_local throw true try typedef typeid typename
union unsigned using virtual void volatile wchar_t while xor xor_eq
""".split())


def keyword_macros(nodes, profile):
    for node in nodes:
        if node.kind == "MacroDefinition" and node.spelling in CPP17_KEYWORDS:
            yield (node.line, f"Ключевое слово «{node.spelling}» используется как имя макроса.",
                   "Выберите собственное имя. Для псевдонима типа используйте using.")


def jumps(nodes, profile):
    for node in nodes:
        if node.kind == "GotoStmt":
            yield node.line, "Явный переход goto.", "Проверьте, можно ли выразить переход обычной структурой управления."


def empty_catches(nodes, profile):
    for node in nodes:
        if node.kind == "CXXCatchStmt" and node.children:
            block = node.children[-1]
            if block.kind == "CompoundStmt" and not block.children:
                yield node.line, "Обработчик catch не выполняет инструкций.", "Уточните, допустимо ли игнорировать исключение."


def empty_loops(nodes, profile):
    for node in nodes:
        if node.kind in {"ForStmt", "CXXForRangeStmt", "WhileStmt"} and node.children:
            body = node.children[-1]
            if body.kind == "NullStmt":
                yield body.line, "Тело цикла состоит из точки с запятой.", "Проверьте, должен ли следующий оператор входить в цикл."


def parameter_count(nodes, profile):
    for node in nodes:
        if node.arity is None:
            continue
        count = node.arity if node.arity >= 0 else sum(c.kind == "ParmDecl" for c in node.children)
        if count > profile.max_params:
            yield node.line, f"Параметров в определении: {count}. Допустимо: {profile.max_params}.", "Проверьте интерфейс функции или измените учебный лимит."


CPP_RULES = build_registry([
    Rule("CPPSTY001", "Переход goto", STYLE, "C++ Core Guidelines · ES.76", CORE+"#Res-goto",
         "Обычный оператор goto. При выходе из вложенных циклов оцените намерение автора.",
         (), jumps, language="cpp"),
    Rule("CPPBUG001", "Пустой обработчик catch", BUG, "Учебная проверка", None,
         "Обработчик с пустым блоком, в том числе с одним комментарием. Проглатывание исключения иногда намеренно.",
         (BASIC,), empty_catches, language="cpp"),
    Rule("CPPBUG002", "Пустой оператор в теле цикла", BUG, "C++ Core Guidelines · ES.85", CORE+"#Res-empty",
         "Тело while, for или range-for — один оператор «;». Явный пустой блок {} допускается.",
         (BASIC,), empty_loops, language="cpp"),
    Rule("CPPBUG003", "Ключевое слово в имени макроса", BUG, "C++17 · [macro.names]",
         "https://timsong-cpp.github.io/cppwp/n4659/macro.names",
         "Активные директивы #define в текущем файле, в которых имя макроса совпадает с ключевым словом C++17. "
         "Использует записи препроцессора Clang, в том числе при ошибке разбора.",
         (BASIC,), keyword_macros, language="cpp", requires_ast=False),
    Rule("CPPHEU001", "Число параметров", HEURISTIC, "Настройка преподавателя", None,
         "Объявленные именованные и безымянные параметры определений функций и методов. "
         "Прототипы и неявный this исключены. Лямбды исключены. Пакет параметров шаблона считается одним параметром.",
         (), parameter_count, Limit("max_params", "Параметров", 0, 4), "cpp"),
])


@dataclass(frozen=True)
class CppProfile:
    enabled: tuple = tuple(CPP_RULES)
    max_params: int = 4
    language = "cpp"
    registry_version = CPP_VERSION
    format_version = 1

    def __post_init__(self):
        if not isinstance(self.enabled, (list, tuple)) or not all(isinstance(c, str) and c in CPP_RULES for c in self.enabled):
            raise ValueError("Неизвестное правило C++.")
        if len(set(self.enabled)) != len(self.enabled):
            raise ValueError("Правило C++ указано дважды.")
        if type(self.max_params) is not int or not 0 <= self.max_params <= 2147483647:
            raise ValueError("Предел параметров C++ — целое число от 0 до 2147483647.")
        object.__setattr__(self, "enabled", tuple(c for c in CPP_RULES if c in self.enabled))

    def as_dict(self):
        return {"language": self.language, "profile_version": self.format_version,
                "enabled": list(self.enabled), "max_params": self.max_params}

    @property
    def fingerprint(self):
        return profile_fingerprint(self.as_dict())

    @classmethod
    def from_dict(cls, data):
        if (not isinstance(data, dict) or set(data) != {"language","profile_version","enabled","max_params"}
                or data["language"] != "cpp" or type(data["profile_version"]) is not int
                or data["profile_version"] != cls.format_version or not isinstance(data["enabled"], list)):
            raise ValueError("Некорректный формат профиля C++.")
        return cls(data["enabled"], data["max_params"])

    @classmethod
    def preset(cls, name):
        if name not in (BASIC, ALL):
            raise ValueError("Неизвестный набор правил C++.")
        return cls(tuple(code for code, rule in CPP_RULES.items() if name == ALL or name in rule.presets))


def analyze_cpp(source, path, label, profile):
    from .clang_ast import read_ast
    from .model import CppFileResult, Finding
    rules = [CPP_RULES[code] for code in profile.enabled]
    try:
        nodes, diagnostics = read_ast(path, source, include_macros=any(not rule.requires_ast for rule in rules))
    except (OSError, AttributeError, UnicodeError) as error:
        issue = Finding("IO001", "Обработка файла", None, str(error), "Проверьте доступность LLVM и исходного файла.")
        return CppFileResult(label, [issue], "unavailable", profile.enabled)
    issues = [Finding("CPPDIAG", "Диагностика C++", line, msg,
                      "Проверьте код, доступность заголовков и совместимость с C++17.")
              for line, msg in diagnostics]
    skipped = []
    for rule in rules:
        if diagnostics and rule.requires_ast:
            skipped.append(rule.code)
            continue
        issues.extend(Finding(rule.code, rule.category, line, message, hint)
                      for line, message, hint in rule.check(nodes, profile))
    issues.sort(key=lambda issue: (issue.line or 0, issue.code))
    return CppFileResult(label, issues, "partial" if diagnostics else "complete", tuple(skipped))
