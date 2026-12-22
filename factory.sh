#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
if [[ -x .venv/bin/python ]]; then
    python=.venv/bin/python
elif command -v python3 >/dev/null 2>&1; then
    python=python3
else
    echo "Установите Python 3.11 или новее." >&2
    exit 1
fi
if ! "$python" -B -c 'import sys, importlib.util as u; sys.exit(not (sys.version_info >= (3,11) and all(u.find_spec(n) for n in ("docx","pypdf","pypdfium2"))))'; then
    echo "Нужны Python 3.11+ и зависимости. Создайте .venv и установите requirements.txt." >&2
    exit 1
fi
exec "$python" -B -m academic_factory "$@"
