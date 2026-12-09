@echo off
setlocal EnableExtensions EnableDelayedExpansion

set "SCRIPT_DIR=%~dp0"
if "%SCRIPT_DIR%"=="" set "SCRIPT_DIR=%CD%\"
set "LOG_FILE=%SCRIPT_DIR%start_server.log"

call :log "=== start_server.bat starting (PID=%PID%, CD=%CD%) ==="

cd /d "%SCRIPT_DIR%" >nul 2>nul
if errorlevel 1 (
  call :fail 1 "Failed to change directory to \"%SCRIPT_DIR%\"."
)

if "%MCP_HOST%"=="" set "MCP_HOST=0.0.0.0"
if "%HOST%"=="" set "HOST=0.0.0.0"
if "%MCP_PORT%"=="" set "MCP_PORT=8765"
if "%PORT%"=="" set "PORT=8765"

call :log "Host=%MCP_HOST% (HOST=%HOST%), Port=%PORT% (MCP_PORT=%MCP_PORT%)"

call :log "[1/5] Checking for processes listening on port %PORT%..."
for /f "tokens=5" %%P in ('netstat -ano 2^>nul ^| findstr /R /C:":%PORT% .*LISTENING"') do (
  set "LPID=%%~P"
  if defined LPID (
    if not "!LPID!"=="0" (
      if not "!LPID!"=="%PID%" (
        call :log "Killing listener PID !LPID! on port %PORT%..."
        taskkill /PID !LPID! /F >> "%LOG_FILE%" 2>&1
      )
    )
  )
)

call :log "[2/5] Stopping any running cloudflared or server processes..."
taskkill /IM cloudflared.exe /F >> "%LOG_FILE%" 2>&1

for %%I in (python.exe python3.exe node.exe) do (
  for /f "tokens=2 delims=," %%P in ('tasklist /FI "IMAGENAME eq %%I" /FO CSV /NH 2^>nul') do (
    set "TPID=%%~P"
    if defined TPID (
      if not "!TPID!"=="0" (
        if not "!TPID!"=="%PID%" (
          call :log "Killing %%I PID !TPID!..."
          taskkill /PID !TPID! /F >> "%LOG_FILE%" 2>&1
        )
      )
    )
  )
)

call :log "[3/5] Checking and installing missing dependencies..."
set "PYTHON_EXE="
set "PYTHON_ARGS="
for /f "delims=" %%P in ('where python 2^>nul') do (
  if not defined PYTHON_EXE (
    echo %%P | findstr /I "WindowsApps" >nul
    if errorlevel 1 (
      "%%P" -c "import sys" >nul 2>nul
      if not errorlevel 1 set "PYTHON_EXE=%%P"
    )
  )
)
if not defined PYTHON_EXE (
  if exist "%LOCALAPPDATA%\Python\bin\python.exe" (
    set "PYTHON_EXE=%LOCALAPPDATA%\Python\bin\python.exe"
  )
)
if not defined PYTHON_EXE (
  where py >nul 2>nul
  if not errorlevel 1 (
    py -3 -c "import sys" >nul 2>nul
    if not errorlevel 1 (
      set "PYTHON_EXE=py"
      set "PYTHON_ARGS=-3"
    )
  )
)

if not defined PYTHON_EXE (
  call :log "[WARN] python not found on PATH."
) else (
  call :log "Using Python: !PYTHON_EXE! !PYTHON_ARGS!"
  if exist "%SCRIPT_DIR%requirements.txt" (
    call :log "Installing Python dependencies from requirements.txt..."
    "!PYTHON_EXE!" !PYTHON_ARGS! -m pip install -r "%SCRIPT_DIR%requirements.txt" >> "%LOG_FILE%" 2>&1
    if errorlevel 1 (
      call :log "[WARN] pip install returned non-zero exit code (see %LOG_FILE%)."
    )
  )
)

where npm >nul 2>nul
if errorlevel 1 (
  call :log "[WARN] npm not found on PATH."
) else (
  if exist "%SCRIPT_DIR%package.json" (
    if not exist "%SCRIPT_DIR%node_modules" (
      call :log "Installing Node dependencies with npm install..."
      call npm install >> "%LOG_FILE%" 2>&1
      if errorlevel 1 (
        call :log "[WARN] npm install --legacy-peer-deps fallback..."
        call npm install --legacy-peer-deps >> "%LOG_FILE%" 2>&1
        if errorlevel 1 (
          call :log "[WARN] npm install failed even with --legacy-peer-deps (see %LOG_FILE%)."
        )
      )
    )
  )
)

where cloudflared >nul 2>nul
if errorlevel 1 (
  call :log "[WARN] cloudflared not found on PATH."
)

call :log "[4/5] Starting MCP server on %MCP_HOST%:%MCP_PORT%..."
if exist "%SCRIPT_DIR%src\server.py" (
  if not defined PYTHON_EXE (
    call :fail 2 "src\server.py exists, but no working Python interpreter was found."
  )
  start "MCP Server (%PORT%)" cmd /k cd /d "%SCRIPT_DIR%" ^&^& "!PYTHON_EXE!" !PYTHON_ARGS! "%SCRIPT_DIR%src\server.py"
  if errorlevel 1 (
    call :fail 3 "Failed to launch MCP Server window (src\server.py)."
  )
) else (
  where npm >nul 2>nul
  if errorlevel 1 (
    call :fail 4 "src\server.py not found and npm is not available on PATH."
  )
  start "MCP Server (%PORT%)" cmd /k "cd /d ""%SCRIPT_DIR%"" && npm run dev"
  if errorlevel 1 (
    call :fail 5 "Failed to launch MCP Server window (npm run dev)."
  )
)

call :log "[5/5] Starting Cloudflare Tunnel..."
where cloudflared >nul 2>nul
if errorlevel 1 (
  call :log "[WARN] Skipping Cloudflare Tunnel start because cloudflared was not found on PATH."
) else (
  set "CF_CONFIG=%USERPROFILE%\.cloudflared\config.yml"
  if exist "%CF_CONFIG%" (
    start "Cloudflare Tunnel" cmd /k "cd /d ""%SCRIPT_DIR%"" && cloudflared tunnel --config ""%CF_CONFIG%"" run"
    if errorlevel 1 (
      call :fail 6 "Failed to launch Cloudflare Tunnel window with config."
    )
  ) else (
    start "Cloudflare Tunnel" cmd /k "cd /d ""%SCRIPT_DIR%"" && cloudflared tunnel run"
    if errorlevel 1 (
      call :fail 7 "Failed to launch Cloudflare Tunnel window."
    )
  )
)

call :log "[DONE] start_server.bat completed cleanly."
exit /b 0

:log
set "MSG=%~1"
echo %MSG%
>> "%LOG_FILE%" echo [%DATE% %TIME%] %MSG%
exit /b 0

:fail
set "EXIT_CODE=%~1"
set "ERR_MSG=%~2"
echo [ERROR] %ERR_MSG%
>> "%LOG_FILE%" echo [%DATE% %TIME%] [ERROR] %ERR_MSG%
echo Log saved to: "%LOG_FILE%"
pause
exit /b %EXIT_CODE%
