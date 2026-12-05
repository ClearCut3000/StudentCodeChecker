"""Выбор правил и порогов. Импорт профилей 0.1 и 0.2."""
import hashlib
import json
from dataclasses import field, make_dataclass
from types import MappingProxyType

from .registry import BASIC as BASIC_PRESET, COMMUNITY, LIMITS, REGISTRY, REGISTRY_VERSION, preset_codes

RULES = MappingProxyType({code: rule.title for code, rule in REGISTRY.items()})
BASIC = preset_codes(BASIC_PRESET)
PROFILE_VERSION = 2
V1_PARAMETERS = ("max_params", "max_line_length", "max_depth")


def profile_fingerprint(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:12]


class _ProfileMethods:
    language = "python"
    registry_version = REGISTRY_VERSION
    format_version = PROFILE_VERSION

    def __post_init__(self):
        if not isinstance(self.enabled, (list, tuple)) or any(
            type(code) is not str or code not in REGISTRY for code in self.enabled
        ):
            raise ValueError("Профиль содержит неизвестное правило.")
        if len(set(self.enabled)) != len(self.enabled):
            raise ValueError("Правило указано дважды.")
        for key, limit in LIMITS.items():
            value = getattr(self, key)
            if type(value) is not int or value < limit.minimum:
                raise ValueError(f"{limit.label}: требуется целое число от {limit.minimum}.")
        ordered = tuple(code for code in REGISTRY if code in self.enabled)
        object.__setattr__(self, "enabled", ordered)

    def as_dict(self):
        return {"profile_version": PROFILE_VERSION, "enabled": list(self.enabled),
                **{key: getattr(self, key) for key in LIMITS}}

    @property
    def fingerprint(self):
        return profile_fingerprint(self.as_dict())

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict):
            raise ValueError("Ожидается объект JSON.")
        if set(data) == {"max_params"}:
            return cls(**data)
        version = data.get("profile_version")
        if type(version) is not int or version not in (1, PROFILE_VERSION):
            raise ValueError("Неизвестная версия формата профиля.")
        keys = V1_PARAMETERS if version == 1 else LIMITS
        if set(data) != {"enabled", "profile_version", *keys} or not isinstance(data["enabled"], list):
            raise ValueError("Некорректные поля профиля.")
        return cls(enabled=data["enabled"], **{key: data[key] for key in keys})

    @classmethod
    def preset(cls, name):
        settings = {key: item.community_default for key, item in LIMITS.items()
                    if name == COMMUNITY and item.community_default is not None}
        return cls(enabled=preset_codes(name), **settings)

# Сохраняем позиционные аргументы API 0.2. Новые параметры берутся из реестра
# и передаются по имени. Profile по-прежнему поддерживает dataclasses.replace.
_fields = [(key, int, field(default=LIMITS[key].default)) for key in V1_PARAMETERS]
_fields.append(("enabled", tuple[str, ...], field(default=BASIC)))
_fields.extend((key, int, field(default=limit.default, kw_only=True))
               for key, limit in LIMITS.items() if key not in V1_PARAMETERS)
Profile = make_dataclass("Profile", _fields, bases=(_ProfileMethods,), frozen=True,
                         namespace={"__module__": __name__})
