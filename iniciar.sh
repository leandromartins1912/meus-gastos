#!/bin/sh
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  echo "Primeira execução: preparando o ambiente..."
  python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt
fi
.venv/bin/python app.py
