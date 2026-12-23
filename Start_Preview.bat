@echo off
setlocal EnableExtensions
pushd "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONPATH=%CD%\src"

if not exist "%CD%\src\idlecrews\__init__.py" goto :unextracted_zip

set "PY_EXE="
set "PY_ARGS="
where py >nul 2>&1
if not errorlevel 1 (
  py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3,9) else 1)" >nul 2>&1
  if not errorlevel 1 (
    set "PY_EXE=py"
    set "PY_ARGS=-3"
  )
)
if not defined PY_EXE (
  for /f "delims=" %%P in ('where python 2^>nul') do (
    if not defined PY_EXE (
      echo "%%~fP" | findstr /i /l /c:"\Microsoft\WindowsApps" >nul 2>&1
      if errorlevel 1 (
        "%%~fP" -c "import sys; raise SystemExit(0 if sys.version_info >= (3,9) else 1)" >nul 2>&1
        if not errorlevel 1 set "PY_EXE=%%~fP"
      )
    )
  )
)

if not defined PY_EXE goto :no_python

"%PY_EXE%" %PY_ARGS% -m idlecrews %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" pause
popd
exit /b %RC%

:unextracted_zip
echo.
echo [IdleCrews] Please EXTRACT the ZIP folder first (Right-click ZIP -^> Extract All).
echo.
pause
popd
exit /b 1

:no_python
echo.
echo ====================================================================
echo  IdleCrews requires Python 3.9 or newer: https://www.python.org/downloads/
echo  Check "Add python.exe to PATH" during installation, then re-run.
echo ====================================================================
echo.
set "OPEN_DL="
set /p "OPEN_DL=Open the Python download page in your browser now? [Y/N]: "
if /i "%OPEN_DL%"=="Y" start "" "https://www.python.org/downloads/"
popd
exit /b 1
