@echo off
setlocal EnableDelayedExpansion

set "TARGET_IP=0.0.0.0"
set "TARGET_PORT=8765"

echo Checking for listeners/blockers on %TARGET_IP%:%TARGET_PORT%...

set "FOUND=0"
for /f "tokens=5" %%P in ('netstat -ano 2^>nul ^| findstr /R /C:"^ *TCP *%TARGET_IP%:%TARGET_PORT% .*LISTENING"') do (
    set "PID_VAL=%%P"
    if not "!PID_VAL!"=="0" (
        set "FOUND=1"
        echo Terminating PID !PID_VAL! listening on %TARGET_IP%:%TARGET_PORT%...
        taskkill /F /T /PID !PID_VAL! >nul 2>&1
    )
)

if "!FOUND!"=="0" (
    echo No active listeners found on %TARGET_IP%:%TARGET_PORT%.
) else (
    ping -n 2 127.0.0.1 >nul
    netstat -ano 2^>nul | findstr /R /C:"^ *TCP *%TARGET_IP%:%TARGET_PORT% .*LISTENING" >nul 2>&1
    if errorlevel 1 (
        echo Confirmed: %TARGET_IP%:%TARGET_PORT% is now clear.
    ) else (
        echo Warning: Some listener may still remain on %TARGET_IP%:%TARGET_PORT%.
    )
)

endlocal
