"""Языки интерфейса, отчётов и командной строки."""
from dataclasses import dataclass
from pathlib import Path

from .cpp import CPP_RULES, CppProfile
from .profile import Profile
from .registry import ALL, BASIC, REGISTRY, PRESET_NAMES


@dataclass(frozen=True)
class Language:
    key: str
    name: str
    suffixes: tuple
    rules: object
    presets: dict
    profile: type
    example: str

    def catalog(self):
        return {"registry_version": self.profile.registry_version, "rules": [r.describe() for r in self.rules.values()]}

    def matches(self, path):
        return path.suffix in self.suffixes or (self.key == "cpp" and path.suffix.lower() in self.suffixes)


PYTHON = Language("python", "Python", (".py",), REGISTRY, PRESET_NAMES, Profile, "example.py")
CPP = Language("cpp", "C++", (".cpp", ".cc", ".cxx", ".C", ".hpp", ".hh", ".hxx", ".h"), CPP_RULES,
               {ALL: "Все правила C++", BASIC: "Потенциальные баги"}, CppProfile, "example.cpp")
LANGUAGES = {lang.key: lang for lang in (PYTHON, CPP)}


def for_path(path):
    return next((lang for lang in LANGUAGES.values() if lang.matches(Path(path))), None)


def profile_from_dict(data):
    if not isinstance(data, dict):
        raise ValueError("Ожидается объект профиля.")
    key = data.get("language", "python")
    if not isinstance(key, str) or key not in LANGUAGES:
        raise ValueError("Неизвестный язык профиля.")
    return LANGUAGES[key].profile.from_dict(data)
