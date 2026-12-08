@echo off
chcp 65001 >nul
cd /d "%~dp0"
py -3 install_dependencies.py
if errorlevel 1 goto error
py -3 manage.py migrate --noinput
if errorlevel 1 goto error
py -3 manage.py air_quality
if errorlevel 1 goto error
echo Набор UCI готов. Запустите start_windows.bat.
pause
exit /b 0
:error
echo Импорт не завершён. Описание ошибки приведено выше.
pause
exit /b 1
