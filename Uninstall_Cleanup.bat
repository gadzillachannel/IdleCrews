@echo off
setlocal EnableExtensions
pushd "%~dp0"
setlocal EnableDelayedExpansion
set "PYTHONUTF8=1"

rem 0. Guard against double-clicking directly inside an unextracted ZIP preview!
if not exist "!CD!\IdleCrews.exe" if not exist "!CD!\src\idlecrews\__init__.py" goto :unextracted_zip
echo.
echo ====================================================================
echo  IdleCrews - Clean Uninstall Helper
echo ====================================================================
echo  This will:
echo   1. Stop any running IdleCrews instance gracefully (ports 47821-47829)
echo   2. Remove optional IdleCrews hooks from Antigravity, Claude Code ^& Cursor
echo   3. Optionally delete cached browser profile, venv ^& settings in:
echo      !LOCALAPPDATA!\IdleCrews
echo  Your source folder itself will NOT be deleted - delete it manually after.
echo.
set "CONFIRM="
set /p "CONFIRM=Continue stopping IdleCrews and removing hook? [Y/N]: "
if /i not "!CONFIRM!"=="Y" (
  echo Cancelled.
  popd
  exit /b 0
)

rem 1. Ask live IdleCrews overlay to quit cleanly across default + fallback ports (and stop leftover IdleCrews.exe / pythonw idlecrews procs on custom ports!)
powershell -NoProfile -Command "$hit=$false; $ports=@(47821..47829); $pidFile=Join-Path $env:LOCALAPPDATA 'IdleCrews\logs\overlay.pid'; if (Test-Path $pidFile) { try { $pm=Get-Content $pidFile -Raw | ConvertFrom-Json; if ($pm.port -and ($ports -notcontains [int]$pm.port)) { $ports=@([int]$pm.port)+$ports } } catch {} }; foreach ($p in $ports) { try { $c = New-Object System.Net.Sockets.TcpClient; $ar = $c.BeginConnect('127.0.0.1', $p, $null, $null); if ($ar.AsyncWaitHandle.WaitOne(120, $false) -and $c.Connected) { $c.Close(); $hit=$true; Invoke-RestMethod -Uri ('http://127.0.0.1:' + $p + '/api/overlay/shutdown') -Method Post -Body '{}' -ContentType 'application/json' -TimeoutSec 2 | Out-Null } else { $c.Close() } } catch {} }; if ($hit) { Start-Sleep -Milliseconds 1800 }; $ip = Get-Process -Name IdleCrews -ErrorAction SilentlyContinue; if ($ip) { $ip | Stop-Process -Force -ErrorAction SilentlyContinue; $ip | Wait-Process -Timeout 5 -ErrorAction SilentlyContinue }; Get-CimInstance Win32_Process -Filter \"Name='python.exe' OR Name='pythonw.exe'\" -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -and $_.CommandLine -match '-m\s+idlecrews' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"

rem 2. Uninstall hooks cleanly (prefers frozen IdleCrews.exe in Portable ZIP; falls back to system Python for Source ZIP!)
if exist "!CD!\IdleCrews.exe" (
  echo Removing optional IDE hooks via IdleCrews.exe --uninstall-cleanup...
  "!CD!\IdleCrews.exe" --uninstall-cleanup
  if errorlevel 1 echo [WARN] Hook cleanup returned non-zero status.
) else (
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
  if defined PY_EXE (
    if exist "!CD!\src\idlecrews\sync_titles.py" "!PY_EXE!" !PY_ARGS! -S "!CD!\src\idlecrews\sync_titles.py" --uninstall-hook
    if exist "!CD!\examples\claude_code_hook.py" "!PY_EXE!" !PY_ARGS! -S "!CD!\examples\claude_code_hook.py" --uninstall
    if exist "!CD!\examples\cursor_hook.py" "!PY_EXE!" !PY_ARGS! -S "!CD!\examples\cursor_hook.py" --uninstall
  )
)

rem 3. Optionally remove cached browser profile, local venv, and app data
echo.
set "DEL_DATA="
set /p "DEL_DATA=Also delete cached settings, venv & profile in !LOCALAPPDATA!\IdleCrews? [Y/N]: "
if /i "!DEL_DATA!"=="Y" goto :do_del_data
goto :cleanup_done

:do_del_data
rem Terminate any orphaned Edge/Chrome/Brave processes still locking IdleCrews's dedicated edge_profile or .overlay_profile
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='msedge.exe' OR Name='chrome.exe' OR Name='brave.exe'\" -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -and ($_.CommandLine -match 'IdleCrews[\\/]+edge_profile' -or $_.CommandLine -match '\.overlay_profile') } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>&1
timeout /t 1 /nobreak >nul
if exist "!LOCALAPPDATA!\IdleCrews" (
  rmdir /s /q "!LOCALAPPDATA!\IdleCrews" 2>nul
  if exist "!LOCALAPPDATA!\IdleCrews" (
    echo [WARN] Some files in !LOCALAPPDATA!\IdleCrews are still locked. Close Edge/Python and delete manually.
  ) else (
    echo Removed !LOCALAPPDATA!\IdleCrews
  )
)
if exist "!CD!\.overlay_profile" (
  rmdir /s /q "!CD!\.overlay_profile" 2>nul
  if exist "!CD!\.overlay_profile" (
    echo [WARN] Could not fully remove legacy .overlay_profile - file still in use.
  ) else (
    echo Removed legacy .overlay_profile
  )
)

:cleanup_done
echo.
echo Cleanup complete. You can now safely delete this IdleCrews folder if desired.
pause
endlocal
popd
exit /b 0

:unextracted_zip
echo.
echo [IdleCrews] Please EXTRACT the ZIP folder first (Right-click ZIP -^> Extract All).
echo.
pause
endlocal
popd
exit /b 1
