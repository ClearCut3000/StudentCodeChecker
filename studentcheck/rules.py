"""Запуск зарегистрированных проверок на общем контексте одного файла."""
from .checks import Context
from .model import Finding
from .registry import REGISTRY


def check_tree(tree, profile, source):
    ctx = Context(tree, source, profile)
    findings = []
    for code in profile.enabled:
        rule = REGISTRY[code]
        for line, message, hint in rule.check(ctx):
            findings.append(Finding(code, rule.category, line, message, hint))
    return sorted(findings, key=lambda item: (item.line, item.code, item.message))
