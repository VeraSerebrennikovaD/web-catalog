@echo off
chcp 65001 >nul
cd /d "%~dp0"
git --version >nul 2>&1
if errorlevel 1 (
  echo Установите Git for Windows с git-scm.com и повторите запуск.
  pause
  exit /b 1
)
git remote get-url origin >nul 2>&1
if errorlevel 1 git remote add origin https://github.com/VeraSerebrennikovaD/web-catalog.git
git push -u origin main
if errorlevel 1 (
  echo.
  echo Загрузка не завершена. Войдите в GitHub через запрос Git Credential Manager.
  echo Если в репозитории появились новые изменения, требуется обычное объединение истории.
  pause
  exit /b 1
)
echo Проект и история коммитов загружены.
pause
