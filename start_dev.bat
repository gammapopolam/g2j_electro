@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

where python >nul 2>&1
if %errorlevel%==0 (
  python dev_server.py %*
  goto :done
)

where py >nul 2>&1
if %errorlevel%==0 (
  py -3 dev_server.py %*
  goto :done
)

echo [ERROR] Python 3 not found in PATH. Please install Python 3 and try again.
pause
exit /b 1

:done
if not %errorlevel%==0 (
  echo.
  echo [ERROR] dev_server.py exited with code %errorlevel%.
  pause
)
endlocal
