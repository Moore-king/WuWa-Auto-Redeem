@echo off
chcp 65001 >nul
cd /d "%~dp0"

rem ============================================================
rem  源码方式启动（改代码时用）。
rem  日常使用建议直接双击 dist\鸣潮自动兑换工具.exe —— 它会自己弹 UAC 提权，
rem  不依赖本机 WorkBuddy 内置 Python 的路径。
rem ============================================================

set "PYW=C:\Users\wds\.workbuddy\binaries\python\versions\3.13.12\pythonw.exe"

if not exist "%PYW%" (
  echo [ERROR] Python not found at:
  echo   %PYW%
  echo Please edit this bat file and set PYW to your pythonw.exe path.
  pause
  exit /b 1
)

rem The game runs elevated (admin). Windows blocks screenshots and message
rem posting from a normal process to a higher-integrity process (UIPI).
rem So this launcher makes sure it runs as administrator.
net session >nul 2>&1
if errorlevel 1 goto ELEVATE

rem Already administrator: launch directly, no console window.
start "" "%PYW%" "%~dp0main.py"
exit /b 0

:ELEVATE
rem Not admin yet: re-run THIS launcher elevated (UAC prompt will appear).
powershell -NoProfile -WindowStyle Hidden -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
if errorlevel 1 (
  echo [WARN] Admin elevation was cancelled.
  echo Windows will block true-background capture and input for the game.
  echo Please double-click this file again and accept the UAC prompt.
  pause
)
exit /b 0
