@echo off
setlocal EnableExtensions EnableDelayedExpansion
title BOM3 Offline Installer (Windows)
cd /d "%~dp0"

rem ============================================================
rem  BOM3 Offline Dependency Installer (Windows)
rem
rem  Installs every Python dependency from the LOCAL wheel folder
rem  (pkgs\win_amd64) into the project .venv. No network is used:
rem  pip runs with --no-index --find-links, so overseas sources
rem  (pypi.org / files.pythonhosted.org) are never contacted.
rem
rem  Usage: double-click this file, or run it from cmd.
rem  Keep this file pure ASCII: Chinese text in .bat + chcp 65001
rem  makes cmd.exe lose byte sync and execute comment fragments.
rem ============================================================

set "HERE=%~dp0"
for %%I in ("%HERE%..\..") do set "PROJECT=%%~fI"
set "PKGDIR=%HERE%pkgs\win_amd64"
set "LOCK=%HERE%requirements-offline.txt"
set "VENV=%PROJECT%\.venv"
set "VENVPY=%VENV%\Scripts\python.exe"

echo ============================================================
echo   BOM3 Offline Installer - step 0/5: layout check
echo ============================================================
if not exist "%PROJECT%\app.py" (
    echo [ERROR] Project root not found: %PROJECT%
    echo         Put this folder back to: ^<project^>\scripts\offline_deploy\
    goto :fail
)
if not exist "%PKGDIR%" (
    echo [ERROR] Local wheel folder missing: %PKGDIR%
    echo         Copy the complete offline package to this machine first.
    goto :fail
)
if not exist "%LOCK%" (
    echo [ERROR] Lock file missing: %LOCK%
    goto :fail
)
set /a WHEELS=0
for %%F in ("%PKGDIR%\*.whl") do set /a WHEELS+=1
if %WHEELS% LSS 10 (
    echo [ERROR] Only %WHEELS% wheels found in %PKGDIR%
    echo         The offline package looks incomplete.
    goto :fail
)
echo [OK] Project : %PROJECT%
echo [OK] Wheels  : %WHEELS% files in %PKGDIR%

rem ---------- step 1: locate Python 3.12 ----------
echo.
echo ============================================================
echo   Step 1/5: locate Python 3.12
echo ============================================================
set "BASE_PY="
if exist "%VENVPY%" (
    "%VENVPY%" -c "import sys;raise SystemExit(0 if sys.version_info[:2]==(3,12) else 1)" >nul 2>nul
    if not errorlevel 1 (
        set "BASE_PY=%VENVPY%"
        echo [OK] Existing .venv interpreter: %VENVPY%
    ) else (
        echo [ERROR] Existing .venv was NOT created with Python 3.12.
        echo         Delete the folder "%VENV%" and run this installer again.
        goto :fail
    )
)
if not defined BASE_PY (
    py -3.12 -c "import sys;raise SystemExit(0 if sys.version_info[:2]==(3,12) else 1)" >nul 2>nul
    if not errorlevel 1 set "BASE_PY=py -3.12"
)
if not defined BASE_PY (
    python -c "import sys;raise SystemExit(0 if sys.version_info[:2]==(3,12) else 1)" >nul 2>nul
    if not errorlevel 1 set "BASE_PY=python"
)
if not defined BASE_PY (
    for %%D in ("%LOCALAPPDATA%\Programs\Python\Python312\python.exe" "%ProgramFiles%\Python312\python.exe" "C:\Python312\python.exe") do (
        if not defined BASE_PY if exist "%%~D" (
            "%%~D" -c "import sys;raise SystemExit(0 if sys.version_info[:2]==(3,12) else 1)" >nul 2>nul
            if not errorlevel 1 set "BASE_PY="%%~D""
        )
    )
)
if not defined BASE_PY (
    echo [ERROR] Python 3.12 not found on this machine.
    for %%F in ("%HERE%installers\python-3.12*.exe") do (
        if exist "%%~F" (
            echo         A bundled installer is available:
            echo         %%~F
            echo         Install it first ^(double-click, tick "Add python.exe to PATH"^),
            echo         then run this script again.
        )
    )
    goto :fail
)
%BASE_PY% -c "import sys;print('[OK] Python', sys.version.split()[0], '->', sys.executable)"

rem ---------- step 2: create / reuse .venv ----------
echo.
echo ============================================================
echo   Step 2/5: prepare virtual environment
echo ============================================================
if not exist "%VENVPY%" (
    echo [..] Creating venv: %VENV%
    %BASE_PY% -m venv "%VENV%"
    if errorlevel 1 (
        echo [ERROR] Failed to create the virtual environment.
        goto :fail
    )
    if not exist "%VENVPY%" (
        echo [ERROR] venv created but python.exe is missing: %VENVPY%
        goto :fail
    )
    echo [OK] Virtual environment created
) else (
    echo [OK] Reusing existing virtual environment
)
"%VENVPY%" -m pip --version >nul 2>nul
if errorlevel 1 (
    echo [..] pip missing in venv, bootstrapping with ensurepip
    "%VENVPY%" -m ensurepip --upgrade >nul 2>nul
)
"%VENVPY%" -m pip --version >nul 2>nul
if errorlevel 1 (
    echo [ERROR] pip is not available inside the virtual environment.
    goto :fail
)
echo [OK] pip: ready

rem ---------- step 3: offline install ----------
echo.
echo ============================================================
echo   Step 3/5: install dependencies from local wheels
echo   source : %PKGDIR%
echo   index  : DISABLED (--no-index, no network access)
echo ============================================================
"%VENVPY%" -m pip install --no-index --find-links "%PKGDIR%" ^
    --disable-pip-version-check --no-warn-script-location ^
    --progress-bar off -r "%LOCK%"
if errorlevel 1 (
    echo.
    echo [ERROR] Offline installation failed. Typical causes:
    echo         1. Python is not 3.12.x on this machine.
    echo         2. A wheel for this platform is missing in %PKGDIR%.
    echo         3. Antivirus blocked files inside the offline folder.
    echo         Scroll up to the first "ERROR: Could not find a version"
    echo         line to see which package is missing.
    goto :fail
)
echo [OK] Dependencies installed

rem rapidocr pulls both opencv-python (GUI) and opencv-python-headless.
rem Re-install headless last so cv2 does not require GUI libs.
"%VENVPY%" -m pip install --no-index --find-links "%PKGDIR%" --disable-pip-version-check ^
    --progress-bar off --force-reinstall --no-deps opencv-python-headless==4.14.0.94 >nul 2>nul
if errorlevel 1 (
    echo [WARN] opencv headless re-order failed - install finished but cv2 may need GUI libs
) else (
    echo [OK] opencv headless applied
)

rem ---------- step 4: self check ----------
echo.
echo ============================================================
echo   Step 4/5: import self-check
echo ============================================================
set "PROBE=flask,sqlalchemy,flask_sqlalchemy,flask_login,flask_wtf,flask_caching,flask_migrate,waitress,openpyxl,pandas,numpy,requests,ezdxf,ezdwg,zxingcpp,rapidocr_onnxruntime,cv2,PIL,dulwich"
"%VENVPY%" -c "import importlib.util,sys;mods='%PROBE%'.split(',');bad=[m for m in mods if importlib.util.find_spec(m) is None];print(f'[OK] all {len(mods)} modules importable') if not bad else print('[ERROR] missing:', ', '.join(bad));sys.exit(1 if bad else 0)"
if errorlevel 1 goto :fail

rem ---------- step 5: done ----------
echo.
echo ============================================================
echo   Step 5/5: finished
echo ============================================================
echo   Interpreter : %VENVPY%
echo   Next step   : start.bat  ^(double-click to launch the system^)
echo.
echo   This installation used local files only - no internet was
echo   required at any point.
echo.
pause
exit /b 0

:fail
echo.
echo Installation aborted. Fix the message above and run again.
pause
exit /b 1
