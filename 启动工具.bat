@echo off
chcp 65001 >nul
cd /d "%~dp0"

rem ============================================================
rem  Source-mode launcher (use this while editing code).
rem  For daily use, double-click:
rem      dist\WuWa Auto Redeem\WuWa Auto Redeem.exe
rem  It bundles its own Python and does NOT depend on WorkBuddy's
rem  built-in Python (which gets wiped when WorkBuddy upgrades).
rem ============================================================
rem  2026-12-07 added dependency self-check.
rem  WorkBuddy replaced the built-in Python (3.13.12 -> 3.13.14) and wiped
rem  site-packages. pythonw has no console, so the ImportError vanished into
rem  nothing and double-clicking did nothing at all. Now we try importing the
rem  key modules first, and auto-run pip install if they are missing.
rem
rem  Keep every message ASCII-only: a batch line containing CJK punctuation
rem  can be mis-parsed by cmd.exe under chcp 65001 (verified on this machine).
rem ============================================================

set "PY=C:\Users\wds\.workbuddy\binaries\python\versions\3.13.12\python.exe"
set "PYW=C:\Users\wds\.workbuddy\binaries\python\versions\3.13.12\pythonw.exe"

if not exist "%PYW%" goto NOPY

rem ---------- 1) dependency self-check ----------
"%PY%" -c "import cv2,numpy,yaml,win32api,win32ui,win32clipboard,pystray,dxcam,pynput,PIL" 2>nul
if not errorlevel 1 goto HASDEPS

echo.
echo [WARN] Python dependencies are missing.
echo [WARN] Usual cause: WorkBuddy upgraded its built-in Python and wiped them.
echo [WARN] Installing now, needs internet, about 1-2 minutes. Do not close this window.
echo.
"%PY%" -m pip install -r requirements.txt
if errorlevel 1 goto PIPFAIL

"%PY%" -c "import cv2,numpy,yaml,win32api,win32ui,win32clipboard,pystray,dxcam,pynput,PIL" 2>nul
if errorlevel 1 goto PIPFAIL
echo.
echo [OK] Dependencies installed. Starting...
echo.

:HASDEPS
rem ---------- 2) elevate and launch ----------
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
  echo [WARN] Windows will block true-background capture and input for the game.
  echo [WARN] Please double-click this file again and accept the UAC prompt.
  pause
)
exit /b 0

:NOPY
echo [ERROR] Built-in Python not found: %PYW%
echo [HINT] WorkBuddy may have moved it. Open this file in Notepad and fix
echo [HINT] the set "PYW=..." line, or just run the exe in dist\ instead.
pause
exit /b 1

:PIPFAIL
echo.
echo [ERROR] Dependency install failed (network problem?).
echo [HINT] Run manually: "%PY%" -m pip install -r requirements.txt
echo [HINT] Or run the exe in dist\ which bundles its own runtime.
pause
exit /b 1
