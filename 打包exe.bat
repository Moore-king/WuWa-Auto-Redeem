@echo off
chcp 65001 >nul
cd /d "%~dp0"

rem ============================================================
rem  打包成 exe（onedir，双击自动请求管理员权限）
rem  产物：dist\WuWa Auto Redeem\WuWa Auto Redeem.exe
rem  发布时把整个 dist\WuWa Auto Redeem 文件夹压缩成 zip 即可。
rem ============================================================

set "PY=C:\Users\wds\.workbuddy\binaries\python\versions\3.13.12\python.exe"
if not exist "%PY%" set "PY=python"

"%PY%" -c "import PyInstaller" >nul 2>&1
if errorlevel 1 goto NOPYI

echo.
echo [1/2] 清理旧产物并开始打包，约需 1~3 分钟...
"%PY%" -m PyInstaller build_exe.spec --noconfirm --clean
if errorlevel 1 goto FAILED

echo.
echo [2/2] 打包完成。
echo   可执行文件：dist\WuWa Auto Redeem\WuWa Auto Redeem.exe
echo   整个文件夹就是成品，压缩成 zip 就能发给别人。
echo.
echo 提醒：首次运行会自动生成 config.yaml，并把模板释放到 assets\templates。
pause
exit /b 0

:NOPYI
echo [ERROR] 当前 Python 没有安装 PyInstaller。
echo   请先执行： "%PY%" -m pip install pyinstaller
pause
exit /b 1

:FAILED
echo [FAILED] 打包失败，请把上面的报错发给我。
pause
exit /b 1
