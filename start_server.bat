@echo off
setlocal EnableExtensions

set "LOG_FILE=%~dp0start_server.log"
echo [%DATE% %TIME%] Starting start_server.bat > "%LOG_FILE%"

cd /d "%~dp0"
if errorlevel 1 (
  echo [ERROR] Failed to change directory to "%~dp0". >> "%LOG_FILE%"
  echo [ERROR] Failed to change directory to "%~dp0".
  pause
  exit /b 1
)

if "%MCP_HOST%"=="" set "MCP_HOST=0.0.0.0"
if "%HOST%"=="" set "HOST=0.0.0.0"
if "%MCP_PORT%"=="" set "MCP_PORT=8765"
if "%PORT%"=="" set "PORT=8765"

echo [1/5] Checking for processes listening on port %PORT%...
for /f "tokens=5" %%P in ('netstat -ano 2^>nul ^| findstr /R /C:":%PORT% .*LISTENING"') do (
  if not "%%P"=="0" (
    if not "%%P"=="%PID%" (
      echo Stopping listener PID %%P on port %PORT%...
      taskkill /PID %%P /F >nul 2>nul
    )
  )
)

echo [2/5] Stopping any running cloudflared or server processes...
taskkill /IM cloudflared.exe /F >nul 2>nul
for /f "tokens=2 delims=," %%P in ('tasklist /FI "IMAGENAME eq python.exe" /FO CSV /NH 2^>nul') do (
  set "CLEAN_PID=%%~P"
  if defined CLEAN_PID if not "!CLEAN_PID!"=="0" (
    echo Stopping python.exe PID !CLEAN_PID!...
    taskkill /PID !CLEAN_PID! /F >nul 2>nul
  )
)
for /f "tokens=2 delims=," %%P in ('tasklist /FI "IMAGENAME eq python3.exe" /FO CSV /NH 2^>nul') do (
  set "CLEAN_PID=%%~P"
  if defined CLEAN_PID if not "!CLEAN_PID!"=="0" (
    echo Stopping python3.exe PID !CLEAN_PID!...
    taskkill /PID !CLEAN_PID! /F >nul 2>nul
  )
)
for /f "tokens=2 delims=," %%P in ('tasklist /FI "IMAGENAME eq node.exe" /FO CSV /NH 2^>nul') do (
  set "CLEAN_PID=%%~P"
  if defined CLEAN_PID if not "!CLEAN_PID!"=="0" (
    echo Stopping node.exe PID !CLEAN_PID!...
    taskkill /PID !CLEAN_PID! /F >nul 2>nul
  )
)

echo [3/5] Checking and installing missing dependencies...
where python >nul 2>nul
if errorlevel 1 (
  echo [WARN] python not found on PATH.
) else (
  if exist "%~dp0requirements.txt" (
    echo Installing Python dependencies from requirements.txt...
    python -m pip install -r "%~dp0requirements.txt"
  )
)

where npm >nul 2>nul
if errorlevel 1 (
  echo [WARN] npm not found on PATH.
) else (
  if exist "%~dp0package.json" (
    if not exist "%~dp0node_modules" (
      echo Installing Node dependencies with npm install...
      npm install
    )
  )
)

where cloudflared >nul 2>nul
if errorlevel 1 (
  echo [WARN] cloudflared not found on PATH. Install Cloudflare Tunnel client if remote tunnel is required.
)

echo [4/5] Starting MCP server on %MCP_HOST%:%MCP_PORT%...
if exist "%~dp0src\server.py" (
  start "MCP Server (%PORT%)" cmd /k python "%~dp0src\server.py"
) else (
  start "MCP Server (%PORT%)" cmd /k npm run dev
)

echo [5/5] Starting Cloudflare Tunnel...
set "CF_CONFIG=%USERPROFILE%\.cloudflared\config.yml"
if exist "%CF_CONFIG%" (
  start "Cloudflare Tunnel" cmd /k cloudflared tunnel --config "%CF_CONFIG%" run
) else (
  start "Cloudflare Tunnel" cmd /k cloudflared tunnel run
)

echo [DONE] Launcher completed. Log: "%LOG_FILE%"
exit /b 0
