@echo off
setlocal EnableExtensions EnableDelayedExpansion

set "SCRIPT_DIR=%~dp0"
if "%SCRIPT_DIR%"=="" set "SCRIPT_DIR=%CD%\"
set "BACKUPS_DIR=%SCRIPT_DIR%backups"
set "AUTO_YES=0"
set "ZIP_PATH="

REM Optional args: restore_backup.bat [path-to-backup.zip] [/y|--yes]
:parse_args
if "%~1"=="" goto args_done
if /I "%~1"=="/y" (set "AUTO_YES=1" & shift & goto parse_args)
if /I "%~1"=="--yes" (set "AUTO_YES=1" & shift & goto parse_args)
if not defined ZIP_PATH set "ZIP_PATH=%~1"
shift
goto parse_args
:args_done

cd /d "%SCRIPT_DIR%" >nul 2>nul
if errorlevel 1 (
  echo [ERROR] Could not cd to "%SCRIPT_DIR%".
  exit /b 1
)

if not exist "%BACKUPS_DIR%" mkdir "%BACKUPS_DIR%" >nul 2>nul

REM Interactive picker if no path argument was provided
if not defined ZIP_PATH (
  echo === Available backups in %BACKUPS_DIR% ===
  set COUNT=0
  for /f "delims=" %%F in ('dir /b /a-d /o-d "%BACKUPS_DIR%\*.zip" 2^>nul') do (
    set /a COUNT+=1
    set "BACKUP_!COUNT!=%BACKUPS_DIR%\%%F"
    echo   [!COUNT!] %%F
  )
  if !COUNT! EQU 0 (
    echo [INFO] No .zip files found in %BACKUPS_DIR%.
  )
  echo.
  set /p "CHOICE=Enter backup number or full .zip path (blank to cancel): "
  if not defined CHOICE (echo Cancelled. & exit /b 0)
  set "CHOICE=!CHOICE:"=!"
  if defined BACKUP_!CHOICE! (
    call set "ZIP_PATH=%%BACKUP_!CHOICE!%%"
  ) else (
    set "ZIP_PATH=!CHOICE!"
  )
)

set "ZIP_PATH=%ZIP_PATH:"=%"
if not exist "%ZIP_PATH%" (
  echo [ERROR] Backup file not found: "%ZIP_PATH%"
  exit /b 2
)
if /I not "%ZIP_PATH:~-4%"==".zip" (
  echo [ERROR] Expected a .zip archive, got: "%ZIP_PATH%"
  exit /b 2
)

echo.
echo Selected backup : "%ZIP_PATH%"
echo Target directory: "%SCRIPT_DIR%"
echo This will:
echo   1. Stop port 8765 listener and cloudflared.exe
echo   2. Remove existing build files and dependencies (node_modules, .venv, __pycache__)
echo      while preserving .git, backups, and restore_backup.bat
echo   3. Extract the selected backup cleanly
echo   4. Build a fresh .venv from the backup's requirements.txt and run clean npm ci/install
echo   5. Launch start_server.bat using the isolated .venv
echo.
if "%AUTO_YES%"=="0" (
  set /p "CONFIRM=Continue? [y/N]: "
  if /I not "!CONFIRM!"=="y" (echo Cancelled. & exit /b 0)
)

echo [1/5] Stopping port 8765 listener and cloudflared...
for /f "tokens=5" %%P in ('netstat -ano 2^>nul ^| findstr /R /C:":8765 .*LISTENING"') do (
  if not "%%~P"=="0" taskkill /PID %%~P /F >nul 2>nul
)
taskkill /IM cloudflared.exe /F >nul 2>nul

echo [2/5] Wiping current build files and old dependencies (keeping .git, backups, restore_backup.bat)...
powershell.exe -NoProfile -Command "$root = '%SCRIPT_DIR%'.TrimEnd('\'); $keep = @('.git','backups','restore_backup.bat'); Get-ChildItem -LiteralPath $root -Force | Where-Object { $keep -notcontains $_.Name } | ForEach-Object { Remove-Item -LiteralPath $_.FullName -Recurse -Force -ErrorAction Stop }"
if errorlevel 1 (
  echo [ERROR] Failed to clean target directory before restore.
  exit /b 3
)

echo [3/5] Extracting backup archive cleanly into %SCRIPT_DIR%...
powershell.exe -NoProfile -Command "Expand-Archive -LiteralPath '%ZIP_PATH%' -DestinationPath '%SCRIPT_DIR%' -Force"
if errorlevel 1 (
  echo [ERROR] Failed to extract "%ZIP_PATH%".
  exit /b 4
)

echo [4/5] Rebuilding isolated dependencies strictly from backup manifests...
set "BASE_PYTHON="
for /f "delims=" %%P in ('where python 2^>nul') do (
  if not defined BASE_PYTHON (
    echo %%P | findstr /I "WindowsApps" >nul
    if errorlevel 1 set "BASE_PYTHON=%%P"
  )
)
if not defined BASE_PYTHON if exist "%LOCALAPPDATA%\Python\bin\python.exe" set "BASE_PYTHON=%LOCALAPPDATA%\Python\bin\python.exe"

set "PY_REQ="
if exist "%SCRIPT_DIR%requirements.lock.txt" (
  set "PY_REQ=%SCRIPT_DIR%requirements.lock.txt"
) else if exist "%SCRIPT_DIR%requirements.txt" (
  set "PY_REQ=%SCRIPT_DIR%requirements.txt"
)
if defined BASE_PYTHON if defined PY_REQ (
  echo   Creating fresh .venv (no system site packages)...
  "%BASE_PYTHON%" -m venv --clear "%SCRIPT_DIR%.venv"
  if errorlevel 1 (
    echo [ERROR] Failed to create clean .venv.
    exit /b 5
  )
  echo   Installing Python dependencies from "!PY_REQ!"...
  "%SCRIPT_DIR%.venv\Scripts\python.exe" -m pip install --no-cache-dir -r "!PY_REQ!"
  if errorlevel 1 (
    echo [ERROR] pip install failed for "!PY_REQ!".
    exit /b 6
  )
  set "PATH=%SCRIPT_DIR%.venv\Scripts;%PATH%"
) else (
  echo   [INFO] Skipping Python venv (missing base python or requirements file).
)

where npm >nul 2>nul
if not errorlevel 1 if exist "%SCRIPT_DIR%package.json" (
  if exist "%SCRIPT_DIR%package-lock.json" (
    echo   Running clean npm ci...
    call npm ci
    if errorlevel 1 (
      echo [WARN] npm ci failed; falling back to npm install...
      call npm install
    )
  ) else (
    echo   Running npm install...
    call npm install
  )
)

echo [5/5] Starting restored build via start_server.bat...
if exist "%SCRIPT_DIR%start_server.bat" (
  call "%SCRIPT_DIR%start_server.bat"
) else (
  echo [WARN] start_server.bat not found in restored backup.
  exit /b 5
)

echo [DONE] Clean restore and dependency rebuild complete.
exit /b 0
