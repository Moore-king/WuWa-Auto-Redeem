@echo off
chcp 65001 >nul
cd /d "%~dp0"

rem ============================================================
rem  WuWa Auto Redeem - launcher (source mode)
rem
rem  IMPORTANT: keep every character in this file ASCII.
rem  cmd.exe reads a .bat file byte by byte and tracks the byte
rem  offset while parsing. A multi-byte character (e.g. Chinese)
rem  inside a comment shifts that offset, so every following line
rem  gets parsed from the wrong position. That silently swallowed
rem  the "start" line and made the program look like it would
rem  not launch at all.
rem
rem  The game runs elevated (admin). Windows blocks screenshots and
rem  message posting from a normal process to a higher-integrity
rem  process (UIPI). So this launcher makes sure it runs as admin.
rem ============================================================

set "PYW=C:\Users\wds\.workbuddy\binaries\python\versions\3.13.12\pythonw.exe"

if not exist "%PYW%" (
  echo [ERROR] Python not found at:
  echo   %PYW%
  echo Please edit this bat file and set PYW to your pythonw.exe path.
  pause
  exit /b 1
)

rem Check whether we already run as administrator.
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
