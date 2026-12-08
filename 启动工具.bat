@echo off
chcp 65001 >nul
cd /d "%~dp0"

rem ============================================================
rem  Source-mode launcher (use this while editing code).
rem  For daily use, double-click:
rem      dist\WuWa Auto Redeem\WuWa Auto Redeem.exe
rem  That exe bundles its own Python runtime; no local Python needed.
rem ============================================================
rem  2026-12-07 added dependency self-check. pythonw has no console,
rem  so a missing package made double-click fail silently with no
rem  message at all. Now we try importing the key modules first and
rem  auto-run pip install if anything is missing.
rem
rem  2026-12-08 Python lookup in order: PYDIR -> PATH -> py launcher
rem  -> common install folders -> portable runtimes. Nothing is
rem  hard-coded to one machine, and every candidate must actually
rem  run before it is accepted (the Microsoft Store "python.exe" is
rem  a 0-byte placeholder that is on PATH but cannot import sys).
rem
rem  Keep every message ASCII-only. Tested 2026-12-08: CJK lines in a
rem  .bat get mis-parsed by cmd.exe (rem lines executed as commands,
rem  words split mid-line) under both UTF-8 and GBK. Chinese usage docs
rem  live in README.md instead.
rem ============================================================

rem ---------- 0) locate Python ----------
rem Optional: pin your Python folder here if detection fails.
rem The folder must contain pythonw.exe; no trailing backslash.
rem     set "PYDIR=C:\Python313"
set "PYW="
set "PY="

if defined PYDIR if exist "%PYDIR%\pythonw.exe" call :USEPY "%PYDIR%\pythonw.exe"
if not defined PYW for /f "delims=" %%i in ('where pythonw 2^>nul') do if not defined PYW call :USEPY "%%i"
if not defined PYW call :PROBE
if not defined PYW goto NOPY

rem ---------- 1) dependency self-check ----------
"%PY%" -c "import cv2,numpy,yaml,win32api,win32ui,win32clipboard,pystray,dxcam,pynput,PIL" 2>nul
if not errorlevel 1 goto HASDEPS

echo.
echo [WARN] Python dependencies are missing.
echo [WARN] Installing required packages from requirements.txt.
echo [WARN] Needs internet, about 1-2 minutes. Do not close this window.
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
echo [ERROR] No working Python found (pythonw.exe).
echo [HINT] 1) Install Python 3.11+ from python.org and tick
echo [HINT]    "Add python.exe to PATH", then double-click this file again.
echo [HINT] 2) Already have Python? Edit this file and set the folder:
echo [HINT]        set "PYDIR=C:\Python313"
echo [HINT] 3) No Python at all? Use the packaged exe instead, it needs none.
pause
exit /b 1

:PIPFAIL
echo.
echo [ERROR] Dependency install failed (network problem?).
echo [HINT] Run manually: "%PY%" -m pip install -r requirements.txt
echo [HINT] Or run the exe in dist\ which bundles its own runtime.
pause
exit /b 1

rem ---------- helper: fallback search ----------
:PROBE
rem a) py launcher (installed by python.org installer)
for /f "delims=" %%i in ('py -3 -c "import sys,os;print(os.path.join(os.path.dirname(sys.executable),'pythonw.exe'))" 2^>nul') do if not defined PYW call :USEPY "%%i"

rem b) common per-user and machine-wide install folders.
rem    Note: do NOT reference %ProgramFiles(x86)% here - the literal
rem    parentheses break the for/if parser once expanded.
for /d %%d in ("%LOCALAPPDATA%\Programs\Python\Python3*" "%ProgramFiles%\Python\Python3*" "%SystemDrive%\Python3*") do if not defined PYW call :USEPY "%%d\pythonw.exe"

rem c) portable runtimes shipped with some tools (never on PATH)
for /d %%d in ("%USERPROFILE%\.workbuddy\binaries\python\versions\*") do if not defined PYW call :USEPY "%%d\pythonw.exe"
exit /b 0

rem ---------- helper: accept a candidate only if it really runs ----------
:USEPY
if not exist "%~1" exit /b 0
set "_candw=%~1"
set "_candp=%_candw:pythonw.exe=python.exe%"
if not exist "%_candp%" exit /b 0
"%_candp%" -c "import sys" >nul 2>&1
if errorlevel 1 exit /b 0
set "PYW=%_candw%"
set "PY=%_candp%"
exit /b 0
