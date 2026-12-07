@echo off
setlocal EnableExtensions
pushd "%~dp0"
set "PYTHONUTF8=1"
echo.
echo ====================================================================
echo  IdleCrews - Clean Uninstall Helper
echo ====================================================================
echo  This will:
echo   1. Stop any running IdleCrews instance gracefully (ports 47821-47829)
echo   2. Remove optional IdleCrews hooks from Antigravity, Claude Code & Cursor
echo   3. Optionally delete cached browser profile, venv & settings in:
echo      %LOCALAPPDATA%\IdleCrews
echo  Your source folder itself will NOT be deleted - delete it manually after.
echo.
set /p "CONFIRM=Continue stopping IdleCrews and removing hook? [Y/N]: "
if /i not "%CONFIRM%"=="Y" (
  echo Cancelled.
  popd
  exit /b 0
)

rem 1. Ask live IdleCrews overlay to quit cleanly across default + fallback ports
powershell -NoProfile -Command "foreach ($p in 47821..47829) { try { Invoke-RestMethod -Uri ('http://127.0.0.1:' + $p + '/api/overlay/shutdown') -Method Post -Body '{}' -ContentType 'application/json' -TimeoutSec 1 | Out-Null } catch {} }" >nul 2>&1
timeout /t 4 /nobreak >nul

rem 2. Uninstall Antigravity hook cleanly (skips Windows Store python stub; preserves all other hooks!)
set "PY_CMD="
where py >nul 2>&1
if not errorlevel 1 (
  py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3,8) else 1)" >nul 2>&1
  if not errorlevel 1 set "PY_CMD=py -3"
)
if not defined PY_CMD (
  where python >nul 2>&1
  if not errorlevel 1 (
    python -c "import sys; raise SystemExit(0 if sys.version_info >= (3,8) else 1)" >nul 2>&1
    if not errorlevel 1 set "PY_CMD=python"
  )
)
if defined PY_CMD (
  if exist "%CD%\src\idlecrews\sync_titles.py" %PY_CMD% -S "%CD%\src\idlecrews\sync_titles.py" --uninstall-hook
  if exist "%CD%\examples\claude_code_hook.py" %PY_CMD% -S "%CD%\examples\claude_code_hook.py" --uninstall
  if exist "%CD%\examples\cursor_hook.py" %PY_CMD% -S "%CD%\examples\cursor_hook.py" --uninstall
)

rem 3. Optionally remove cached browser profile, local venv, and app data
echo.
set /p "DEL_DATA=Also delete cached settings, venv & profile in %LOCALAPPDATA%\IdleCrews? [Y/N]: "
if /i "%DEL_DATA%"=="Y" goto :do_del_data
goto :cleanup_done

:do_del_data
if exist "%LOCALAPPDATA%\IdleCrews" (
  rmdir /s /q "%LOCALAPPDATA%\IdleCrews" 2>nul
  if exist "%LOCALAPPDATA%\IdleCrews" (
    echo [WARN] Some files in %LOCALAPPDATA%\IdleCrews are still locked. Close Edge/Python and delete manually.
  ) else (
    echo Removed %LOCALAPPDATA%\IdleCrews
  )
)
if exist "%CD%\.overlay_profile" (
  rmdir /s /q "%CD%\.overlay_profile" 2>nul
  if exist "%CD%\.overlay_profile" (
    echo [WARN] Could not fully remove legacy .overlay_profile - file still in use.
  ) else (
    echo Removed legacy .overlay_profile
  )
)

:cleanup_done
echo.
echo Cleanup complete! You can now safely delete this IdleCrews folder if desired.
pause
popd
exit /b 0
