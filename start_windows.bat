@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  py -3 -m venv .venv
  if errorlevel 1 goto error
)
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto error
.venv\Scripts\python.exe launch.py
if errorlevel 1 goto error
exit /b
:error
echo.
echo Не удалось запустить приложение. Проверьте Python 3.11 или новее и доступ к PyPI.
pause
