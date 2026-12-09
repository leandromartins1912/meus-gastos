@echo off
cd /d "%~dp0"
echo Atualizando o Meus Gastos no Docker...
docker compose up -d --build
if errorlevel 1 (
  echo.
  echo Deu erro. Confira se o Docker Desktop esta aberto.
  pause
  exit /b 1
)
timeout /t 3 >nul
start http://localhost:5050
echo Pronto! Pode fechar esta janela.
timeout /t 10
