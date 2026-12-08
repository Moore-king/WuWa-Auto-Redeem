@echo off
chcp 65001 >nul
cd /d "%~dp0"

rem ============================================================
rem  Source-mode launcher (use this while editing code).
rem  For daily use, double-click:
rem      dist\WuWa Auto Redeem\WuWa Auto Redeem.exe
rem  It bundles its own Python and does NOT depend on the
rem  portable Python runtime (which gets wiped on upgrades).
rem ============================================================
rem  2026-12-07 added dependency self-check.
rem  Upgrading the Python runtime wiped its site-packages. pythonw has
rem  no console, so the ImportError vanished into nothing and
rem  double-clicking did nothing at all. Now we try importing the key
rem  modules first, and auto-run pip install if they are missing.
rem
rem  2026-12-08 removed the hard-coded Python path. Python is now found
rem  through PYDIR (optional) or PATH, so this file works on any machine.
rem
rem  Keep every message ASCII-only: a batch line containing CJK
rem  punctuation can be mis-parsed by cmd.exe under chcp 65001.
rem ============================================================

rem ---------- 0) locate Python ----------
rem Optional: pin your Python folder here if it is not on PATH.
rem The folder must contain pythonw.exe; no trailing backslash.
rem     set "PYDIR=C:\Python313"
set "PYW="
set "PY="
if defined PYDIR if exist "%PYDIR%\pythonw.exe" call :USEPY "%PYDIR%\pythonw.exe"
if not defined PYW for /f "delims=" %%i in ('where pythonw 2^>nul') do call :USEPY "%%i"
if not defined PYW goto NOPY

rem ---------- 1) dependency self-check ----------
"%PY%" -c "import cv2,numpy,yaml,win32api,win32ui,win32clipboard,pystray,dxcam,pynput,PIL" 2>nul
if not errorlevel 1 goto HASDEPS

echo.
echo [WARN] Python dependencies are missing.
echo [WARN] Usual cause: the Python runtime was upgraded and wiped them.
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
echo [ERROR] pythonw.exe was not found.
echo [HINT] Install Python 3.11+ and tick "Add python.exe to PATH", or edit
echo [HINT] this file and set PYDIR to your Python folder, for example:
echo [HINT]     set "PYDIR=C:\Python313"
echo [HINT] Or just run the exe in dist\ which needs no Python at all.
pause
exit /b 1

:PIPFAIL
echo.
echo [ERROR] Dependency install failed (network problem?).
echo [HINT] Run manually: "%PY%" -m pip install -r requirements.txt
echo [HINT] Or run the exe in dist\ which bundles its own runtime.
pause
exit /b 1

rem ---------- helper: derive python.exe from pythonw.exe ----------
:USEPY
set "PYW=%~1"
set "PY=%PYW:pythonw.exe=python.exe%"
exit /b 0
