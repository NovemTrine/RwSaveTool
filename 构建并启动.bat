@echo off
setlocal
chcp 936 >nul
cd /d "%~dp0"
title Rain World 存档分析器 - 构建并启动

rem ==================================================================
rem 双击这个 bat ＝ 构建前端（web\src → ui\dist）+ 启动。
rem
rem 改了前端代码就双击它；只改后端（core\*.py）用「启动.bat」即可。
rem 构建失败会中止，不会拿旧产物启动 —— 避免"以为改了其实没生效"。
rem ==================================================================

if not exist ".venv\Scripts\python.exe" (
    echo [错误] 找不到 .venv\Scripts\python.exe
    echo        先建虚拟环境并装依赖，见「启动.bat」的提示。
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

echo [2/2] 启动 ...
start "" ".venv\Scripts\pythonw.exe" main.py
exit /b 0
