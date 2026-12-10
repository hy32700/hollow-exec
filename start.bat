@echo off
setlocal
chcp 65001 >nul
title HollowExec - Local Workbench

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start.ps1" %*
set "EXIT_CODE=%ERRORLEVEL%"

if not "%EXIT_CODE%"=="0" (
    echo.
    echo [HollowExec] 启动异常退出（错误码 %EXIT_CODE%），请检查上方日志。
    echo %cmdcmdline% | find /i "/c" >nul
    if not errorlevel 1 pause
)

endlocal & exit /b %EXIT_CODE%
