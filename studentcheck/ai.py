"""Перевод пожеланий в проверяемый проект изменений профиля."""
import json
import os
import platform
import sys
from dataclasses import dataclass
from string import Template

from .ai_models import verify
from .profile import Profile
from .languages import LANGUAGES, PYTHON, CPP
from .cpp import CppProfile

MAX_INSTRUCTION = 700
MAX_LIMIT = 2147483647


@dataclass(frozen=True)
class Proposal:
    status: str
    before: Profile | CppProfile
    after: Profile | CppProfile
    reason: str = ""

    def changes(self):
        lines = []
        for code, rule in LANGUAGES[self.before.language].rules.items():
            was, now = code in self.before.enabled, code in self.after.enabled
            if was != now:
                lines.append(f"{code} · {rule.title} — {'выкл. → вкл.' if now else 'вкл. → выкл.'}")
            if rule.limit:
                key = rule.limit.key
                old, new = getattr(self.before, key), getattr(self.after, key)
                if old != new:
                    lines.append(f"{code} · {rule.limit.label} — {old} → {new}")
        return lines


def validate(base, answer):
    if not isinstance(answer, dict) or set(answer) != {"status", "edits", "reason"}:
        raise ValueError("Неизвестный формат ответа модели.")
    status, edits, reason = answer["status"], answer["edits"], answer["reason"]
    if status not in ("propose", "clarify", "unsupported") or not isinstance(edits, list) or type(reason) is not str:
        raise ValueError("Некорректный ответ модели.")
    if status != "propose":
        if edits or not reason.strip():
            raise ValueError("Для уточнения или неподдерживаемой просьбы ожидается объяснение без изменений.")
        return Proposal(status, base, base, reason.strip())
    rules = LANGUAGES[base.language].rules
    settings = base.as_dict()
    enabled, touched = set(base.enabled), set()
    for edit in edits:
        if not isinstance(edit, dict) or set(edit) != {"rule", "action", "value"}:
            raise ValueError("Неизвестный формат изменения.")
        code, action, value = edit["rule"], edit["action"], edit["value"]
        if type(code) is not str or code not in rules or code in touched:
            raise ValueError("Неизвестное или повторно указанное правило.")
        if type(value) is not int:
            raise ValueError("Требуется целочисленное значение.")
        if action == "limit":
            limit = rules[code].limit
            if limit is None or not limit.minimum <= value <= MAX_LIMIT:
                raise ValueError(f"Недопустимый порог {code}.")
            settings[limit.key] = value
            enabled.add(code)
        elif action in ("on", "off") and value == 0:
            if action == "on":
                enabled.add(code)
            else:
                enabled.discard(code)
        else:
            raise ValueError("Неизвестная операция или лишний параметр.")
        touched.add(code)
    settings["enabled"] = list(enabled)
    return Proposal(status, base, type(base).from_dict(settings), reason.strip())


# Ключи протокола читаемы моделью. Новые правила получают свой код по умолчанию.
NAMES = {"STY001": "function_names", "STY003": "public_docstrings", "STY004": "separate_imports",
         "BUG001": "mutable_defaults", "BUG002": "bare_except", "BUG003": "unused_comparison"}
NAMES.update({"CPPSTY001": "goto_statement", "CPPBUG001": "empty_catch", "CPPBUG002": "empty_loop_statement",
              "CPPBUG003": "keyword_macro"})


def setting_keys(language):
    return {(r.limit.key if r.limit else NAMES.get(code, code)): code for code, r in language.rules.items()}


def sparse_grammar(language=PYTHON):
    available = setting_keys(language)
    def literal(value):
        return json.dumps(json.dumps(value), ensure_ascii=False)
    keys = " | ".join(literal(k) for k in available)
    limits = " | ".join(literal(k) for k, c in available.items() if language.rules[c].limit)
    grammar = Template(r'''root ::= "{" ws (special | pairs)? ws "}"
special ::= ($clarify | $unsupported) ws ":" ws string
pairs ::= pair (ws "," ws pair)*
pair ::= flag ws ":" ws ("true" | "false") | limit ws ":" ws number | $only ws ":" ws "[" ws (flag (ws "," ws flag)*)? ws "]"
flag ::= $flags
limit ::= $limits
number ::= "-"? ("0" | [1-9] [0-9]{0,9})
string ::= "\"" ([^"\\\x00-\x1F] | "\\" ["\\/bfnrt])* "\""
ws ::= [ \t\n]{0,3}
''')
    return grammar.substitute(clarify=literal("clarify"), unsupported=literal("unsupported"),
                              only=literal("only"), flags=keys, limits=limits)


def parse_patch(patch, language=PYTHON):
    available = setting_keys(language)
    if not isinstance(patch, dict):
        raise ValueError("Ожидался объект с настройками.")
    for status in ("clarify", "unsupported"):
        if status in patch:
            if len(patch) != 1:
                raise ValueError("Нельзя одновременно изменить профиль и запросить уточнение.")
            return {"status": status, "edits": [], "reason": patch[status]}
    edits = []
    for key, value in patch.items():
        if key == "only":
            if len(patch) != 1 or not isinstance(value, list) or any(type(v) is not str or v not in available for v in value):
                raise ValueError("Некорректный выбор единственного набора правил.")
            for name, code in available.items():
                edits.append({"rule": code, "action": "on" if name in value else "off", "value": 0})
        elif key in available:
            action = ("on" if value else "off") if type(value) is bool else "limit"
            edits.append({"rule": available[key], "action": action, "value": 0 if type(value) is bool else value})
        else:
            raise ValueError("В ответе неизвестное правило.")
    return {"status": "propose", "edits": edits, "reason": ""}


def distinct(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Модель указала параметр дважды.")
        result[key] = value
    return result


def system_prompt(language=PYTHON):
    catalog = [f"{key}: {language.rules[code].title}" for key, code in setting_keys(language).items()]
    if language == CPP:
        return """Ты переводишь указания преподавателя по C++ в короткие JSON-правки.
Меняй только явно названные правила. Для проверки, которую нужно включить, значение true. Для отключения false.
max_params — целое число, допустимый максимум параметров. Если предупреждения начинаются с N, максимум N-1.
Если явно просят оставить только отдельные проверки, верни {"only":["название"]}. Сохранить всё как есть — {}.
Если в задании отсутствует нужная проверка, верни {"unsupported":"объяснение"}. Если просьба неясна, верни {"clarify":"вопрос"}.
Доступные настройки:
""" + "\n".join(catalog)
    constraints = "All thresholds are nonnegative; line and prose length must be positive. max_line_length applies to every line."
    return f"Translate the Russian instruction into a minimal JSON settings patch for a {language.name} linter." + """
For a supported rule: true = enable, false = disable, integer = enable and set the inclusive maximum.
Change ONLY what the teacher requests. 'Starting at N' means maximum N minus one.
For an unclear, conflicting or invalid request return {"clarify":"specific question in Russian"}.
For an unavailable feature or mixed unsupported request return {"unsupported":"reason in Russian"}.
""" + constraints + """
Rules are global. To keep only a subset use {"only":["key"]}. To keep everything unchanged return {}.
Available keys:
""" + "\n".join(catalog)


EXAMPLES = (
    ("Сделай предел вложенности равным восьми.", '{"max_depth":8}'),
    ("Теперь допускай любое имя функции и следи за импортом.", '{"function_names":false,"separate_imports":true}'),
    ("Слишком длинным считаем комментарий от 61 символа.", '{"max_prose_length":60}'),
    ("Сократи допустимую вложенность, значение выберем позже.", '{"clarify":"Какой максимум вложенности задать?"}'),
    ("Найди неиспользуемые переменные.", '{"unsupported":"В реестре нет проверки неиспользуемых переменных."}'),
)


CPP_EXAMPLES = (
    ("Для функций максимум восемь аргументов.", '{"max_params":8}'),
    ("Не ругайся на goto.", '{"goto_statement":false}'),
    ("Предупреждай, если #define подменяет ключевое слово.", '{"keyword_macro":true}'),
    ("Предупреждай о catch с пустыми фигурными скобками.", '{"empty_catch":true}'),
    ("Разрешаю функции с шестью параметрами.", '{"max_params":6}'),
    ("Выводи предупреждение с третьего параметра.", '{"max_params":2}'),
    ("Оставь только замечания по безусловному переходу.", '{"only":["goto_statement"]}'),
    ("Разреши пустые циклы и сигнализируй о goto.", '{"empty_loop_statement":false,"goto_statement":true}'),
    ("Проверяй отступы.", '{"unsupported":"В реестре C++ нет проверки отступов."}'),
    ("Поменяй допустимое число аргументов.", '{"clarify":"Какой максимум параметров задать?"}'),
)


def instruction_text(text):
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_INSTRUCTION:
        raise ValueError(f"Введите инструкцию длиной от 1 до {MAX_INSTRUCTION} символов.")
    if "<|" in text:
        raise ValueError("Служебные маркеры модели в инструкции не поддерживаются.")
    return text.strip()


class LocalModel:
    def __init__(self, spec, path, language=PYTHON):
        from llama_cpp import Llama, LlamaGrammar, LLAMA_SPLIT_MODE_NONE
        verify(path, spec)
        self.language = language
        self.threads = min(4, os.cpu_count() or 1)
        self.metal = sys.platform == "darwin" and platform.machine() == "arm64"
        options = dict(model_path=str(path), n_ctx=3072, n_batch=256, n_threads=self.threads,
                       n_threads_batch=self.threads, seed=17, verbose=False)
        if self.metal:
            try:
                self.engine = Llama(**options, n_gpu_layers=-1)
            except (ValueError, RuntimeError):
                self.metal = False
        if not self.metal:
            # main_gpu=-1 excludes Metal devices even when using a Metal-enabled wheel.
            self.engine = Llama(**options, n_gpu_layers=0, split_mode=LLAMA_SPLIT_MODE_NONE,
                                main_gpu=-1, offload_kqv=False)
        self.grammar = LlamaGrammar.from_string(sparse_grammar(language), verbose=False)
        self.prefix = "<|im_start|>system\n" + system_prompt(language) + "<|im_end|>\n"
        self.assistant = "<|im_end|>\n<|im_start|>assistant\n"
        if "Qwen3" in spec.title:
            self.assistant += "<think>\n\n</think>\n\n"

    def request(self, profile, text):
        settings = {}
        if profile.language != self.language.key:
            raise ValueError("Язык модели и настроек различается.")
        for key, code in setting_keys(self.language).items():
            limit = self.language.rules[code].limit
            settings[key] = (getattr(profile, limit.key) if limit else True) if code in profile.enabled else False
        examples = "".join("<|im_start|>user\n" + question + self.assistant + answer + "<|im_end|>\n"
                           for question, answer in (CPP_EXAMPLES if self.language == CPP else EXAMPLES))
        question = instruction_text(text)
        if self.language == CPP:
            # Примеры и реальный запрос имеют одинаковый вид. Текущее состояние
            # даём как контекст системы, чтобы модель не копировала весь профиль в ответ.
            prefix = self.prefix.removesuffix("<|im_end|>\n")
            prefix += "\nТекущий профиль: " + json.dumps(settings) + "<|im_end|>\n"
            prompt = prefix + examples + "<|im_start|>user\n" + question + self.assistant
        else:
            prompt = (self.prefix + examples + "<|im_start|>user\nCurrent: " + json.dumps(settings)
                      + "\nInstruction: " + question + self.assistant)
        output = self.engine(prompt, grammar=self.grammar, temperature=0, max_tokens=220,
                             repeat_penalty=1.0, stop=["<|im_end|>"], echo=False)["choices"][0]
        if output["finish_reason"] == "length":
            raise ValueError("Модель исчерпала лимит ответа. Сократите или разделите инструкцию.")
        return parse_patch(json.loads(output["text"], object_pairs_hook=distinct), self.language)
