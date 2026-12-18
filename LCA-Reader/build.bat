@echo off
setlocal
pushd "%~dp0"
set "PY=python"
if exist "..\.venv\Scripts\python.exe" set "PY=..\.venv\Scripts\python.exe"
"%PY%" -m PyInstaller --onefile --noconfirm --console --name LcaReader reader.py
set "RESULT=%ERRORLEVEL%"
popd
exit /b %RESULT%
