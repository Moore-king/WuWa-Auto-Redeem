@echo off
chcp 65001 >nul
cd /d "%~dp0"

rem ============================================================
rem  Build the standalone exe (onedir; auto-requests admin on launch).
rem  Output: dist\WuWa Auto Redeem\WuWa Auto Redeem.exe
rem  Release: zip the whole dist\WuWa Auto Redeem folder.
rem  Requires: Python 3.11+ with pyinstaller installed.
rem
rem  Keep every message ASCII-only: CJK lines in a .bat get mis-parsed
rem  by cmd.exe (tested 2026-12-08 with UTF-8 and GBK; rem lines were
rem  executed and words split mid-line). Chinese docs live in README.md.
rem ============================================================

rem  Python: prefer PATH. If installed elsewhere, uncomment and edit:
rem  set "PYDIR=C:\Python313"
set "PY="
if defined PYDIR if exist "%PYDIR%\python.exe" set "PY=%PYDIR%\python.exe"
if not defined PY for /f "delims=" %%i in ('where python 2^>nul') do set "PY=%%i"
if not defined PY goto NOPY

"%PY%" -c "import PyInstaller" >nul 2>&1
if errorlevel 1 goto NOPYI

echo.
echo [1/2] Cleaning old output and building, about 1-3 minutes...
"%PY%" -m PyInstaller build_exe.spec --noconfirm --clean
if errorlevel 1 goto FAILED

echo.
echo [2/2] Build finished.
echo   Exe: dist\WuWa Auto Redeem\WuWa Auto Redeem.exe
echo   Zip the whole folder to share it.
echo.
echo Note: config.yaml is generated on first run; templates are bundled.
pause
exit /b 0

:NOPY
echo [ERROR] python.exe was not found.
echo   Install Python 3.11+ and tick "Add python.exe to PATH",
echo   or set PYDIR in this file, for example:
echo       set "PYDIR=C:\Python313"
pause
exit /b 1

:NOPYI
echo [ERROR] PyInstaller is not installed for this Python.
echo   Run: "%PY%" -m pip install pyinstaller
pause
exit /b 1

:FAILED
echo [FAILED] Build failed. Copy the error above and send it to the author.
pause
exit /b 1
