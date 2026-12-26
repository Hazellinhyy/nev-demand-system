@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
if exist .venv\Scripts\python.exe (
  .venv\Scripts\python.exe start.py %*
) else (
  where py >nul 2>nul
  if errorlevel 1 (
    python start.py %*
  ) else (
    py -3 start.py %*
  )
)
set "result=%errorlevel%"
popd
if not "%result%"=="0" if "%~1"=="" pause
exit /b %result%
