@echo off
chcp 65001 >nul
cd /d "%~dp0"

rem ============================================================
rem  Build the standalone exe (onedir; auto-requests admin on launch).
rem  Output:  dist\WuWa Auto Redeem\WuWa Auto Redeem.exe
rem  Release: dist\WuWa-Auto-Redeem-vX.X.X.zip  (folder inside the zip)
rem  Requires: Python 3.11+ with pyinstaller installed.
rem ============================================================
rem  2026-12-08 Python lookup now matches the launcher: PYDIR -> PATH
rem  -> py launcher -> common install folders -> portable runtimes.
rem  Before this, only `where python` was tried, so a machine whose
rem  Python is not on PATH (e.g. a portable runtime) could build nothing.
rem  Every candidate must actually run before it is accepted.
rem
rem  Also added the zip step: the folder is useless if the user zips
rem  its *contents* and loses the "WuWa Auto Redeem" top folder or the
rem  _internal directory. One command, correct layout, versioned name.
rem
rem  Keep every message ASCII-only: CJK lines in a .bat get mis-parsed
rem  by cmd.exe (tested 2026-12-08 with UTF-8 and GBK; rem lines were
rem  executed and words split mid-line). Chinese docs live in README.md.
rem ============================================================

rem ---------- 0) locate python.exe ----------
rem  Optional: pin your Python folder here if detection fails.
rem  set "PYDIR=C:\Python313"
set "PY="

if defined PYDIR if exist "%PYDIR%\python.exe" set "PY=%PYDIR%\python.exe"
if not defined PY for /f "delims=" %%i in ('where python 2^>nul') do if not defined PY call :USEPYEXE "%%i"
if not defined PY call :PROBE
if not defined PY goto NOPY

"%PY%" -c "import PyInstaller" >nul 2>&1
if errorlevel 1 goto NOPYI

rem ---------- 1) build ----------
echo.
echo [1/3] Cleaning old output...
if exist "dist\WuWa Auto Redeem" rmdir /s /q "dist\WuWa Auto Redeem"

echo [2/3] Building, about 1-3 minutes...
"%PY%" -m PyInstaller build_exe.spec --noconfirm --clean
if errorlevel 1 goto FAILED
if not exist "dist\WuWa Auto Redeem\WuWa Auto Redeem.exe" goto FAILED

rem ---------- 2) package for release ----------
echo [3/3] Packing release zip...
set "VER="
rem Read the version via a temp file instead of `for /f ... in (`"%PY%" -c ...`)`.
rem In usebackq mode cmd splits the quoted exe path on its own quotes, so the
rem command name became  C:\...\python.exe" -c "from  and the version silently
rem fell back to "unknown" (zip name became vunknown.zip - tested 2026-12-08).
"%PY%" -c "from app.version import VERSION;print(VERSION)" > "%TEMP%\wwver.tmp" 2>nul
if exist "%TEMP%\wwver.tmp" set /p VER=<"%TEMP%\wwver.tmp"
if exist "%TEMP%\wwver.tmp" del /q "%TEMP%\wwver.tmp" >nul 2>&1
if not defined VER set "VER=unknown"
set "OUT=dist\WuWa-Auto-Redeem-v%VER%.zip"
if exist "%OUT%" del /q "%OUT%"

rem Windows 10 1803+ ships bsdtar as System32\tar.exe: it writes a real zip
rem and handles 200MB+ far faster than Compress-Archive. -C dist keeps the
rem top folder. IMPORTANT: call it by full path. A bare "tar" can resolve to
rem GNU tar (e.g. Git Bash on PATH), which does NOT write zip for -a: it
rem silently emits an uncompressed TAR named .zip. GitHub accepts the upload
rem but users cannot extract it (this actually happened with the first
rem v0.11.0 zip). If bsdtar is missing, or the output is not a real zip
rem (first two bytes must be "PK"), fall back to Compress-Archive.
set "SYS_TAR=%SystemRoot%\System32\tar.exe"
if exist "%SYS_TAR%" (
  "%SYS_TAR%" -a -c -f "%OUT%" -C dist "WuWa Auto Redeem" 2>nul
) else (
  echo [WARN] Windows bsdtar was not found; PowerShell fallback will be used.
)

rem Zip sanity check: first two bytes must be 80,75 ("PK"). Wrong format or
rem missing file -> delete it and repack with Compress-Archive.
powershell -NoProfile -Command "try{$b=Get-Content -LiteralPath '%OUT%' -Encoding Byte -TotalCount 2; exit [int](-not ($b.Count -eq 2 -and $b[0] -eq 80 -and $b[1] -eq 75))}catch{exit 1}" 2>nul
if errorlevel 1 (
  if exist "%OUT%" del /q "%OUT%" >nul 2>&1
  echo [WARN] tar did not produce a valid zip, packing with PowerShell...
  powershell -NoProfile -Command "Compress-Archive -Path 'dist\WuWa Auto Redeem' -DestinationPath '%OUT%' -CompressionLevel Optimal -Force"
)

echo.
if exist "%OUT%" (
  echo [OK] Exe:  dist\WuWa Auto Redeem\WuWa Auto Redeem.exe
  echo [OK] Zip:  %OUT%   ^(this is the file to upload to Releases^)
) else (
  echo [OK] Exe:  dist\WuWa Auto Redeem\WuWa Auto Redeem.exe
  echo [WARN] Zip creation failed. Right-click the folder and send to
  echo [WARN] compressed folder, keep the top folder inside the zip.
)
echo.
echo Note: config.yaml is generated on first run; templates are bundled,
echo       so the zip works on a machine with no Python installed.
echo.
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

rem ---------- helper: fallback search ----------
:PROBE
rem a) py launcher (installed by python.org installer)
for /f "delims=" %%i in ('py -3 -c "import sys;print(sys.executable)" 2^>nul') do if not defined PY call :USEPYEXE "%%i"

rem b) common per-user and machine-wide install folders.
rem    Note: do NOT reference %ProgramFiles(x86)% here - the literal
rem    parentheses break the for/if parser once expanded.
for /d %%d in ("%LOCALAPPDATA%\Programs\Python\Python3*" "%ProgramFiles%\Python\Python3*" "%SystemDrive%\Python3*") do if not defined PY call :USEPYEXE "%%d\python.exe"

rem c) portable runtimes shipped with some tools (never on PATH)
for /d %%d in ("%USERPROFILE%\.workbuddy\binaries\python\versions\*") do if not defined PY call :USEPYEXE "%%d\python.exe"
exit /b 0

rem ---------- helper: accept a candidate only if it really runs ----------
:USEPYEXE
if not exist "%~1" exit /b 0
"%~1" -c "import sys" >nul 2>&1
if errorlevel 1 exit /b 0
set "PY=%~1"
exit /b 0
