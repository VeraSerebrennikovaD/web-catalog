@echo off
chcp 65001 >nul
cd /d "%~dp0"
py -3 install_dependencies.py
if errorlevel 1 goto error
py -3 launch.py
if errorlevel 1 goto error
exit /b 0
:error
echo.
echo Запуск остановлен. Подробности ошибки приведены выше.
pause
exit /b 1
