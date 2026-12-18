@echo off
chcp 65001 >nul
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo [!] 未找到 Python，请先安装 Python 3.12 x64 并勾选 Add to PATH
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo [*] 创建虚拟环境 .venv ...
  python -m venv .venv
)

.venv\Scripts\python.exe -c "import sys,struct; sys.exit(0 if sys.version_info >= (3,12) and struct.calcsize('P') == 8 else 1)"
if errorlevel 1 (
  echo [!] 请使用 64 位 Python 3.12 或更高版本
  pause
  exit /b 1
)
echo [*] 安装依赖（首次较慢，请耐心等待）...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
  echo [!] 依赖安装失败，请检查网络后重试
  pause
  exit /b 1
)

echo.
echo [OK] 安装完成，双击 run.bat 启动
pause
