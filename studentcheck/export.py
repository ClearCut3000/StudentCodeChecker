"""Сохранение профилей и автономных HTML-отчётов."""
import json
import os
import tempfile
from html import escape
from pathlib import Path

from .model import ENGINE_VERSION, Report
from .profile import Profile
from .cpp import CppProfile
from .languages import LANGUAGES, PYTHON, profile_from_dict


def write_text(path: Path, content: str) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        name = Path(temp.name)
    try:
        name.write_text(content, encoding="utf-8")
        os.replace(name, path)
    finally:
        name.unlink(missing_ok=True)


def save_profile(path: Path, profile: Profile | CppProfile) -> None:
    write_text(path, json.dumps(profile.as_dict(), ensure_ascii=False, indent=2) + "\n")


def load_profile(path: Path) -> Profile | CppProfile:
    return profile_from_dict(json.loads(path.read_text(encoding="utf-8-sig")))


def html_report(report: Report) -> str:
    p = report.profile
    language = LANGUAGES[p.language]
    parts = ['<!doctype html><html lang="ru"><meta charset="utf-8"><title>Проверка кода</title>',
             '<meta name="viewport" content="width=device-width,initial-scale=1"><style>',
             'body{font:16px/1.55 system-ui,sans-serif;color:#172830;margin:3rem auto;max-width:56rem;padding:0 1.2rem;overflow-wrap:anywhere}'
             'h1{line-height:1.2}h2{margin-top:2rem}li{margin:.7rem 0}small{color:#35505a}'
             'code{background:#eef4f2;padding:.1em .4em}article{border-top:1px solid #cedbd8}</style>',
             '<main><h1>Результаты проверки кода</h1>',
             f'<p>Файлов: {len(report.files)} · Замечаний: {report.finding_count}</p>',
             f'<small>{language.name} · Ядро {ENGINE_VERSION} · Реестр {p.registry_version} · Формат профиля {p.format_version} · Профиль {p.fingerprint}</small>',
             f'<p>Правила: {", ".join(p.enabled) or "только диагностика разбора"}.</p>']
    for code in p.enabled:
        rule = language.rules[code]
        param = f" · {rule.limit.label}: {getattr(p, rule.limit.key)}" if rule.limit else ""
        parts.append(f'<div><code>{code}</code> {escape(rule.title)} · {basis_link(rule)}{escape(param)}</div>')
    for error in report.input_errors:
        parts.append(f'<p><strong>Ошибка входных данных.</strong> {escape(error)}</p>')
    for file in report.files:
        parts.append(f'<article><h2>{escape(file.path)}</h2>')
        if file.parse_notice:
            parts.append(f'<p><strong>{escape(file.parse_notice)}</strong></p>')
        if file.findings:
            parts.append('<ol>')
            for issue in file.findings:
                location = f'Строка {issue.line}' if issue.line is not None else 'Файл целиком'
                parts.append(f'<li><small>{location} · <code>{escape(issue.code)}</code> · '
                             f'{escape(issue.category)}</small><br><strong>{escape(issue.message)}</strong>'
                             f'<br>{escape(issue.hint)}</li>')
            parts.append('</ol>')
        else:
            parts.append('<p>Замечаний по выбранному профилю нет.</p>')
        parts.append('</article>')
    return '\n'.join(parts + ['</main></html>'])

def basis_link(rule):
    name = escape(rule.basis)
    return f'<a href="{escape(rule.url, quote=True)}">{name}</a>' if rule.url else name


def catalog_html(language=PYTHON):
    parts = [f"<h1>Реестр правил {language.name}</h1><p>Версия {language.profile.registry_version}</p>"]
    for rule in language.rules.values():
        parts.append(f"<h3>{rule.code} · {escape(rule.title)}</h3>"
                     f"<p>{escape(rule.category)} · {basis_link(rule)}</p><p>{escape(rule.scope)}</p>")
        if rule.limit:
            limit = rule.limit
            text = f"{limit.label}. Минимум {limit.minimum}, исходное значение {limit.default}."
            if limit.community_default is not None:
                text += f" В профиле PEP — {limit.community_default}."
            parts.append(f"<p>{escape(text)}</p>")
    return "\n".join(parts)
