@echo off
setlocal
pushd "%~dp0" || exit /b 1
where py >nul 2>&1
if errorlevel 1 (
  python desktop.py
) else (
  py -3 desktop.py
)
if errorlevel 1 pause
popd
