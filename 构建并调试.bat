@echo off
setlocal
chcp 936 >nul
cd /d "%~dp0"
title Rain World 存档分析器 - 构建并调试（DevTools）

rem ==================================================================
rem 和「构建并启动.bat」一样先构建，但用 python.exe 前台启动并带 --debug：
rem   · 保留控制台，后端的 print / 异常能直接看到
rem   · 窗口里按 F12 打开 DevTools（Console 里可以直接调 __rwTest.*）
rem ==================================================================

if not exist ".venv\Scripts\python.exe" (
    echo [错误] 找不到 .venv\Scripts\python.exe
    pause
    exit /b 1
)

if not exist "web\node_modules" (
    echo [提示] web\node_modules 不存在，先装前端依赖：
    echo          cd web
    echo          npm ci
    pause
    exit /b 1
)

echo [1/2] 构建前端 ...
pushd web
call npx vite build --logLevel warn
set "RC=%ERRORLEVEL%"
popd
if not "%RC%"=="0" (
    echo.
    echo [错误] 构建失败（退出码 %RC%），界面没有更新。
    pause
    exit /b %RC%
)

echo.
echo [2/2] 启动（DevTools 模式）...
echo       窗口内按 F12 开 DevTools；Console 里可直接用：
echo         __rwTest.openRoom('GW','GW_B08')     打开房间卡
echo         __rwTest.roomCard()                  读房间卡全部读数
echo         __rwTest.graph()                     读关系图读数
echo       要热更新（改完立刻生效）请另开终端：
echo         cd web ^&^& npm run dev
echo         然后 .venv\Scripts\python.exe main.py --url http://localhost:5173/ --debug
echo.

".venv\Scripts\python.exe" main.py --debug
echo.
echo 程序已退出，退出码 %ERRORLEVEL%
pause
