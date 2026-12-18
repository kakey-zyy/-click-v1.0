@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" exit /b 1
"%PY%" -m PyInstaller --version >nul 2>&1
if errorlevel 1 "%PY%" -m pip install "pyinstaller>=6,<7"
if errorlevel 1 exit /b 1
call "LCA-Reader\build.bat"
if errorlevel 1 exit /b 1
"%PY%" tools\prepare_reader.py
if errorlevel 1 exit /b 1
"%PY%" main.py --self-check
if errorlevel 1 exit /b 1
"%PY%" -m PyInstaller --noconfirm --distpath "dist\安可click" --workpath "build\Workflow" FoxholeClicker.spec
if errorlevel 1 exit /b 1
"dist\安可click\安可click.exe" --self-check
if errorlevel 1 exit /b 1
if exist "Workflow.md" copy /y "Workflow.md" "dist\安可click\Workflow.md" >nul
copy /y "build\LCA-Reader-source.zip" "dist\安可click\LCA-Reader-source.zip" >nul
"%PY%" tools\package_release.py
if errorlevel 1 exit /b 1
echo OK dist\安可click\安可click.exe
endlocal
