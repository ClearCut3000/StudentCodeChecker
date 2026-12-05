"""Детерминированные ограничения языка настроек перед локальным выводом."""
import re

from .languages import PYTHON, CPP


def message(status, reason):
    return {"status": status, "edits": [], "reason": reason}


# Каталог задаёт один глобальный профиль. Отдельные возможности языка задания
# можно поддержать здесь после появления соответствующих настроек в анализаторе.
OUT_OF_SCOPE = (
    (r"(?:[\w.*-]+/|\*\.py\b)|(?:только|кроме)\s+(?:в\s+|для\s+)?(?:папк|каталог|файл)",
     "Профиль задаёт общие правила. Отдельные настройки для путей и файлов пока недоступны."),
    (r"покрыти\w*\s+(?:кода\s+)?тест|покры\w*\s+(?:\w+\s+){0,2}тест",
     "Реестр не измеряет тестовое покрытие. Требование о покрытии можно убрать и отправить пожелание повторно."),
    (r"аннотац\w*\s+тип|типизаци|type\s+hints?",
     "Проверка аннотаций типов пока отсутствует в реестре."),
    (r"(?:верн|правильн|корректн)\w*\s+(?:ответ|результат)|корректност\w*\s+алгоритм",
     "Анализатор проверяет исходный текст. Для оценки правильности результата требуется отдельная проверка программы."),
)

TOPICS = {
    "max_line_length": r"строк\w*\s+код|исходн\w*\s+код|физическ\w*\s+(?:\w+\s+){0,2}строк|всех\s+строк",
    "max_prose_length": r"комментари|docstring|строк\w*\s+документац",
    "max_params": r"параметр|аргумент",
    "max_depth": r"вложен|глубин",
}


# Запись HEU001 задаёт только верхнюю границу. Различаем поиск
# объявлений с нулём параметров и явное задание нулевого максимума.
PARAMETER = r"(?:аргумент|параметр)\w*"
ZERO = r"(?:0|н[оу]ль|н[оу]ля|н[оу]лю)"
UPPER = r"(?:максимум|максимальное\s+(?:число|количество)|(?:верхний\s+)?(?:лимит|предел)(?:\s+(?:числа|количества))?)"
EXPLICIT_ZERO_MAX = re.compile(
    rf"(?:(?:установи|задай|поставь|выставь)\s+)?"
    rf"(?:{UPPER}\s+{PARAMETER}\s*(?:(?:равным|равен|до)\s+|[=:—-]\s*)?{ZERO}"
    rf"|(?:максимум|не\s+(?:более|больше))\s+{ZERO}\s+{PARAMETER})[.!]?"
)
NO_PARAMETERS = re.compile(
    rf"\bбез\s+(?:(?:единого|явных|входных|дополнительных|обязательных)\s+)?{PARAMETER}"
    rf"|\bбез(?:аргумент|параметр)\w*"
    rf"|\bс\s+(?:нул[её]м|нол[её]м|0)\s+{PARAMETER}"
    rf"|\bс\s+нулевым\s+(?:числом|количеством)\s+{PARAMETER}"
)
CALLABLE = re.compile(r"\b(?:метод|функци)\w*")
REPORT = re.compile(r"\b(?:маркир|помеч|помет|отмеч|отмет|выдел|найди|наход|покаж|запрет|предупрежд|предупред|сообщ|сигнализир)\w*")
ZERO_QUESTION = ("Правило числа параметров задаёт максимум для функций и методов. При максимуме 0 замечание "
                 "получат объявления с одним или более учитываемыми параметрами. "
                 "Если нужен этот режим, введите «Максимум параметров 0».")


CPP_UNAVAILABLE = re.compile(
    r"\b(?:pep\s*[- ]?\d+|docstrings?|snake_case)\b|утеч\w*\s+памят|"
    r"длин\w*\s+строк|\bотступ\w*|неиспользуем\w*\s+переменн"
)


# Область просьбы нужна только для проверки ответа. Семантику инструкции
# разбирает модель, а расширение области изменений требует уточнения.
CPP_TOPICS = {
    "CPPSTY001": r"\bgoto\b|безусловн\w*\s+переход",
    "CPPBUG001": r"\bcatch\b|обработчик\w*|исключени",
    "CPPBUG002": r"\b(?:for|while)\b|цикл|точк\w*\s+с\s+запятой",
    "CPPBUG003": r"#\s*define\b|макрос|ключев\w*\s+слов",
    "CPPHEU001": PARAMETER,
}
CPP_ONLY = re.compile(r"\bостав\w*\s+(?:включ[её]нн\w*\s+)?(?:только|лишь)\b")
CPP_KEEP = re.compile(r"(?:ничего не меняй(?: в (?:текущих|действующих) (?:настройках|проверках))?"
                      r"|(?:оставь|сохрани) (?:вс[её]|профиль|настройки) (?:как есть|без изменений))[.!]?")


def review_cpp_scope(base, answer, instruction):
    from .ai import validate
    proposed = validate(base, answer).after
    mentioned = {code for code, pattern in CPP_TOPICS.items()
                 if code.lower() in instruction or re.search(pattern, instruction)}
    changed = set(base.enabled) ^ set(proposed.enabled)
    if proposed.max_params != base.max_params:
        changed.add("CPPHEU001")
    if CPP_ONLY.search(instruction) and mentioned:
        if set(proposed.enabled) != mentioned:
            return message("clarify", "Перечислите проверки, которые нужно оставить включёнными.")
        if proposed.max_params == base.max_params:
            return answer
    if changed - mentioned:
        return message("clarify", "Предложение затрагивает дополнительные проверки. "
                       "Укажите название одного правила C++ и желаемое изменение.")
    return answer


def review_instruction(text, language=PYTHON):
    text = " ".join(text.lower().replace("ё", "е").split())
    for pattern, reason in OUT_OF_SCOPE:
        if re.search(pattern, text):
            return message("unsupported", reason)
    if language == CPP and CPP_KEEP.fullmatch(text):
        return message("propose", "")
    if language == CPP and CPP_UNAVAILABLE.search(text):
        return message("unsupported", "Эта проверка отсутствует в реестре C++. Доступные правила — "
                       + ", ".join(rule.title for rule in CPP.rules.values()) + ".")
    if EXPLICIT_ZERO_MAX.fullmatch(text):
        arity_rule = next(rule for rule in language.rules.values() if rule.limit and rule.limit.key == "max_params")
        return {"status": "propose", "edits": [{"rule": arity_rule.code, "action": "limit", "value": 0}], "reason": ""}
    if CALLABLE.search(text) and NO_PARAMETERS.search(text):
        if REPORT.search(text) and not re.search(r"\bне\b|\bтолько\s+без", text):
            return message("unsupported", "В реестре пока нет проверки, которая отмечает объявления без "
                           "параметров. Проверка числа параметров срабатывает при превышении максимума.")
        return message("clarify", "Нужно выделить объявления без параметров или задать общий максимум? "
                       + ZERO_QUESTION)
    if re.search(r"(?<!\w)[−-]\s*\d+|\bминус\s+(?:\d+|[а-я]+)", text):
        return message("clarify", "У правил нет отрицательных порогов. Какое допустимое значение задать?")
    if re.search(r"(?:не\s+(?:реш\w*|указ\w*|определ\w*|выбр\w*)|(?:выбер\w*|уточн\w*)\s+(?:позже|потом))", text):
        return message("clarify", "Какой конкретный предел следует использовать?")
    topics = [key for key, pattern in TOPICS.items() if re.search(pattern, text)]
    if language == PYTHON and "длин" in text and not topics and not re.search(r"строк|текст", text):
        return message("clarify", "Какую длину проверять — физические строки кода или отдельно комментарии и строки документации?")
    if len(topics) == 1 and re.search(r"одновременно|сразу|либо|\bили\b", text):
        numbers = set(re.findall(r"(?<!\w)\d+(?!\w)", text))
        if len(numbers) > 1:
            return message("clarify", "Для одного параметра указано несколько чисел. Какой максимум использовать?")
    return None


def review_answer(answer, instruction="", language=PYTHON, base=None):
    # Семантика двух порогов относится к физическим строкам, которые также
    # могут быть комментариями. Условие срабатывает только при явном задании пары.
    if answer["status"] != "propose":
        return answer
    values = {}
    for edit in answer["edits"]:
        rule = language.rules.get(edit["rule"])
        if edit["action"] == "limit" and rule and rule.limit:
            if rule.limit.key == "max_params" and edit["value"] == 0:
                normalized = " ".join(instruction.lower().replace("ё", "е").split())
                if not EXPLICIT_ZERO_MAX.fullmatch(normalized):
                    return message("clarify", ZERO_QUESTION)
            values[rule.limit.key] = edit["value"]
            if type(edit["value"]) is int and edit["value"] < rule.limit.minimum:
                return message("clarify", f"{rule.limit.label} — целое число от {rule.limit.minimum}. Какой предел задать?")
    if {"max_line_length", "max_prose_length"} <= values.keys() and values["max_prose_length"] > values["max_line_length"]:
        return message("clarify", "Общий предел строки сработает раньше предела для комментария. Какие два максимума использовать?")
    if language == CPP and base is not None:
        return review_cpp_scope(base, answer, instruction.casefold())
    return answer
