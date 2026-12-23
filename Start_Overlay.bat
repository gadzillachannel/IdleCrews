@echo off
setlocal EnableExtensions
pushd "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONPATH=%CD%\src"

rem 0. Guard against double-clicking directly inside an unextracted ZIP preview!
if not exist "%CD%\src\idlecrews\__init__.py" goto :unextracted_zip

rem 1. Locate Python 3.9+ (supports default python.org install via py.exe OR real python on PATH, skipping WindowsApps stub)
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

rem 2. Fast path A: dedicated IdleCrews local venv already bootstrapped
set "VENV_DIR=%LOCALAPPDATA%\IdleCrews\.venv"
set "VENV_PY=%VENV_DIR%\Scripts\python.exe"
set "VENV_PYW=%VENV_DIR%\Scripts\pythonw.exe"
if exist "%VENV_PY%" (
  "%VENV_PY%" -c "import pystray, win32gui, PIL, psutil" >nul 2>&1
  if not errorlevel 1 goto :launch_venv_py
)

rem 3. Fast path B: system Python already has optional Windows overlay packages installed
"%PY_EXE%" %PY_ARGS% -c "import pystray, win32gui, PIL, psutil" >nul 2>&1
if not errorlevel 1 goto :launch_sys_py

rem 4. First-run automatic setup into %LOCALAPPDATA%\IdleCrews\.venv (works even inside Program Files!)
echo.
echo [IdleCrews] First-time Windows Overlay setup...
echo Installing lightweight dependencies (pystray, pywin32, Pillow, psutil) into:
echo   %VENV_DIR%
echo.
if not exist "%LOCALAPPDATA%\IdleCrews" mkdir "%LOCALAPPDATA%\IdleCrews"
"%PY_EXE%" %PY_ARGS% -m venv --clear "%VENV_DIR%"
if errorlevel 1 goto :setup_failed
"%VENV_PY%" -m pip install --disable-pip-version-check --retries 2 --timeout 15 -r "%CD%\requirements.txt"
if errorlevel 1 goto :setup_failed
"%VENV_PY%" -c "import pystray, win32gui, PIL, psutil" >nul 2>&1
if errorlevel 1 goto :setup_failed

echo.
echo [IdleCrews] Setup complete! Launching transparent desktop overlay...
goto :launch_venv_py

:launch_venv_py
"%VENV_PY%" -c "import os,subprocess,sys; d=os.path.dirname(sys.executable); pw=os.path.join(d,'pythonw.exe'); exe=pw if os.path.exists(pw) else sys.executable; subprocess.Popen([exe,'-m','idlecrews','--overlay']+sys.argv[1:], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x08000000|0x00000008, close_fds=True)" %*
popd
exit /b 0

:launch_sys_py
rem Launch pythonw.exe directly via Python subprocess (UTF-8 safe for Thai/CJK usernames AND py -3 safe!)
"%PY_EXE%" %PY_ARGS% -c "import os,subprocess,sys; d=os.path.dirname(sys.executable); pw=os.path.join(d,'pythonw.exe'); exe=pw if os.path.exists(pw) else sys.executable; subprocess.Popen([exe,'-m','idlecrews','--overlay']+sys.argv[1:], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x08000000|0x00000008, close_fds=True)" %*
popd
exit /b 0

:unextracted_zip
echo.
echo ====================================================================
echo  [IdleCrews] Please EXTRACT the ZIP folder first!
echo  Right-click IdleCrews-*.zip -^> Extract All...
echo  Then open the extracted folder and double-click Start_Overlay.bat
echo ====================================================================
echo.
pause
popd
exit /b 1

:no_python
echo.
echo ====================================================================
echo  IdleCrews requires Python 3.9 or newer (free from python.org).
echo  During installation, CHECK "Add python.exe to PATH", then re-run.
echo  Download URL: https://www.python.org/downloads/
echo ====================================================================
echo.
set "OPEN_DL="
set /p "OPEN_DL=Open the Python download page in your browser now? [Y/N]: "
if /i "%OPEN_DL%"=="Y" start "" "https://www.python.org/downloads/"
popd
exit /b 1

:setup_failed
echo.
echo [IdleCrews] Could not install Windows overlay packages (offline or blocked pip).
echo Launching Zero-Install Browser Preview mode instead (requires 0 extra packages)...
echo.
"%PY_EXE%" %PY_ARGS% -m idlecrews %*
pause
popd
exit /b 1
