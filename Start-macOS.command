#!/bin/bash
# Запуск из распакованной папки, включая пути с пробелами.
set -eu
cd "$(dirname "$0")"
if [[ ! -x .venv/bin/python ]]; then
    found=""
    for py in python3 python3.14 python3.13 python3.12 python3.11 python3.10; do
        if command -v "$py" >/dev/null 2>&1 && "$py" -c 'import sys; sys.exit(not ((3,10) <= sys.version_info[:2] < (3,16)))'; then
            found="$py"
            break
        fi
    done
    if [[ -z "$found" ]]; then
        echo "Для интерфейса требуется Python версии 3.10–3.15. Установите подходящую версию Python и повторите запуск."
        exit 2
    fi
    "$found" -m venv .venv
fi
if ! .venv/bin/python -c 'import importlib.metadata as m; from PySide6 import QtWidgets; assert m.version("PySide6-Essentials") == "6.12.0"' 2>/dev/null; then
    echo "Первоначальная установка PySide6 из PyPI. Требуется интернет."
    .venv/bin/python -m pip install --disable-pip-version-check -r requirements-gui.txt
fi
exec .venv/bin/python -m studentcheck.gui
