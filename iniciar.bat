@echo off
cd /d "%~dp0"
if not exist .venv (
  echo Primeira execucao: preparando o ambiente...
  python -m venv .venv
  .venv\Scripts\python -m pip install -q -r requirements.txt
)
.venv\Scripts\python app.py
pause
