@echo off
setlocal
chcp 936 >nul
cd /d "%~dp0"
title Rain World 存档分析器 - 验收检查

rem ==================================================================
rem 验收脚本的菜单入口。跑的都是真实 WebView2 窗口，窗口会自己开合，
rem 别去点它、也别同时开两个（抢 _roomcache 会互相干扰）。
rem 产物截图在 build\_shots\。
rem ==================================================================

if not exist ".venv\Scripts\python.exe" (
    echo [错误] 找不到 .venv\Scripts\python.exe
    pause
    exit /b 1
)

if not exist "ui\dist\index.html" (
    echo [错误] 没有 ui\dist\index.html
    echo        先双击「构建并启动.bat」构建一次，再回来跑检查。
    pause
    exit /b 1
)

:menu
echo.
echo ================ 选一个要跑的项目 ================
echo   1. 房间卡        check_room.py     89 条，约 3 分钟
echo   2. 区域地图      check_map.py      约 5 分钟
echo   3. 基线四节      baseline.py       数值 / 契约 / 指纹 / 公式
echo   4. 依次跑 1 2 3
echo   0. 退出
echo =================================================
set "SEL="
set /p "SEL=输入编号后回车: "
if "%SEL%"=="1" goto room
if "%SEL%"=="2" goto map
if "%SEL%"=="3" goto base
if "%SEL%"=="4" goto all
if "%SEL%"=="0" goto end
goto menu

:room
echo.
echo ---- check_room ----
".venv\Scripts\python.exe" build\check_room.py
goto done

:map
echo.
echo ---- check_map ----
".venv\Scripts\python.exe" build\check_map.py
goto done

:base
echo.
echo ---- baseline ----
".venv\Scripts\python.exe" build\baseline.py
goto done

:all
echo.
echo ---- 1/3 check_room ----
".venv\Scripts\python.exe" build\check_room.py
echo.
echo ---- 2/3 check_map ----
".venv\Scripts\python.exe" build\check_map.py
echo.
echo ---- 3/3 baseline ----
".venv\Scripts\python.exe" build\baseline.py
goto done

:done
echo.
echo 跑完了。截图在 build\_shots\，失败项看上面的 ^(x^) 行。
pause
goto menu

:end
exit /b 0
