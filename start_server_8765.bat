@echo off
setlocal EnableExtensions

cd /d "%~dp0"
if errorlevel 1 (
  echo [ERROR] Failed to change directory to "%~dp0".
  exit /b 1
)

if "%MCP_HOST%"=="" set "MCP_HOST=0.0.0.0"
if "%HOST%"=="" set "HOST=0.0.0.0"
if "%MCP_PORT%"=="" set "MCP_PORT=8765"
if "%PORT%"=="" set "PORT=8765"

echo [1/4] Checking for existing listener on port %PORT%...
for /f "tokens=5" %%P in ('netstat -ano 2^>nul ^| findstr /R /C:":%PORT% .*LISTENING"') do (
  if not "%%P"=="0" (
    echo Stopping existing port %PORT% listener PID %%P...
    taskkill /PID %%P /F >nul 2>nul
  )
)

echo [2/4] Refreshing existing cloudflared process if running...
taskkill /IM cloudflared.exe /F >nul 2>nul

echo [3/4] Starting Cloudflare Tunnel in a separate window...
set "CF_CONFIG=%USERPROFILE%\.cloudflared\config.yml"
if exist "%CF_CONFIG%" (
  start "Cloudflare Tunnel" cmd /k cloudflared tunnel --config "%CF_CONFIG%" run
) else (
  start "Cloudflare Tunnel" cmd /k cloudflared tunnel run
)

echo [4/4] Starting MCP Server in a separate window on %MCP_HOST%:%MCP_PORT%...
start "MCP Server (8765)" cmd /k python "%~dp0src\server.py"
exit /b 0
