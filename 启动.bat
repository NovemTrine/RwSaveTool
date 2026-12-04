@echo off
setlocal
chcp 936 >nul
cd /d "%~dp0"
title Rain World 存档分析器

rem ==================================================================
rem 启动顺序：源码优先，打包版兜底。
rem
rem 界面现在是 Vue 构建产物 ui\dist（由本机回环服务加载）。
rem 改了 web\src 里的前端代码，要先重新构建才会生效 —— 用
rem 「构建并启动.bat」，它会把 web\src 构建进 ui\dist 再启动。
rem ==================================================================

if exist "ui\dist\index.html" for %%F in ("ui\dist\index.html") do echo [界面] ui\dist\index.html  修改于 %%~tF  大小 %%~zF 字节
if not exist "ui\dist\index.html" (
    echo [提示] 还没有 ui\dist\index.html，先在 web\ 下执行 npm ci ^&^& npm run build
    echo        或直接双击「构建并启动.bat」（它会构建一次）。
)
echo.

if exist ".venv\Scripts\pythonw.exe" (
    echo [源码] 用 .venv 运行 main.py
    start "" ".venv\Scripts\pythonw.exe" main.py
    exit /b 0
)

set "RW_REL="
for /d %%D in ("release\RwSaveTool-v*") do set "RW_REL=%%~fD"
if defined RW_REL if exist "%RW_REL%\RwSaveTool.exe" (
    echo [打包] 没有 .venv，启动 %RW_REL%\RwSaveTool.exe
    echo        注意：这是打包版，界面冻结在打包那一天。
    start "" "%RW_REL%\RwSaveTool.exe"
    exit /b 0
)

if exist "dist\RwSaveTool\RwSaveTool.exe" (
    echo [打包] 没有 .venv，启动 dist\RwSaveTool\RwSaveTool.exe
    start "" "dist\RwSaveTool\RwSaveTool.exe"
    exit /b 0
)

echo [错误] 既没有 .venv，也没有打包版。
echo        先建虚拟环境：python -m venv .venv
echo                      .venv\Scripts\pip install -r requirements.txt
pause
exit /b 1
