@echo off
title BACKUP SYSTEM - Cai dat
rem Cai moi truong Python (.venv) theo vai tro cua may:
rem   install.bat            may chu (server, kho) hoac may tram (agent)
rem   install.bat console    may quan tri: them app desktop Backup Console (PySide6)
rem   install.bat dev        may phat trien: them cong cu test (moto) va dong goi .exe (PyInstaller)
rem Dat bien NO_PAUSE=1 de khong dung lai cuoi (chay tu script khac).

cd /d "%~dp0"

set "ROLE=%~1"
if "%ROLE%"=="" set "ROLE=server"
set "REQ="
if /i "%ROLE%"=="server" set "REQ=requirements.txt"
if /i "%ROLE%"=="console" set "REQ=requirements-console.txt"
if /i "%ROLE%"=="dev" set "REQ=requirements-dev.txt"
if not defined REQ (
    echo [LOI] Vai tro "%ROLE%" khong hop le. Dung: install.bat [server^|console^|dev]
    exit /b 2
)
echo BACKUP SYSTEM - Cai dat (%ROLE%: %REQ%)
echo.

rem Uu tien trinh khoi chay py (co san khi cai Python tu python.org), roi den python tren PATH
set PYBOOT=
py -3.11 --version > nul 2>&1 && set "PYBOOT=py -3.11"
if not defined PYBOOT (
    python --version > nul 2>&1 && set "PYBOOT=python"
)
if not defined PYBOOT (
    echo [LOI] Chua co Python 3.11. Cai tai https://www.python.org/downloads/windows/
    goto :end_fail
)
%PYBOOT% --version

if not exist ".venv\Scripts\python.exe" (
    echo [1/2] Tao moi truong ao .venv ...
    %PYBOOT% -m venv .venv
    if errorlevel 1 goto :fail
)

echo [2/2] Cai thu vien theo %REQ% (dung phien ban da pin) ...
.venv\Scripts\python.exe -m pip install --disable-pip-version-check -r %REQ%
if not errorlevel 1 goto :done

if exist "wheels\" (
    echo Khong co Internet - cai tu thu muc wheels ...
    .venv\Scripts\python.exe -m pip install --disable-pip-version-check --no-index --find-links=wheels -r %REQ%
    if not errorlevel 1 goto :done
)

:fail
echo.
echo [LOI] Khong cai duoc. Neu may khong co Internet: chay "download_wheels.bat %ROLE%"
echo       tren may co mang, chep thu muc "wheels" sang day roi chay lai.
:end_fail
if not defined NO_PAUSE pause
exit /b 1

:done
echo.
echo [OK] Xong. Chay:
if /i "%ROLE%"=="server" (
    echo    server\start_server.bat   ^(tren PC lam may chu^)
    echo    agent\start_agent.bat     ^(tren may can sao luu, quyen Administrator^)
    echo    May quan tri can app desktop: install.bat console
)
if /i "%ROLE%"=="console" echo    desktop\start_console.bat  ^(app quan tri Backup Console^)
if /i "%ROLE%"=="dev" echo    powershell -ExecutionPolicy Bypass -File tasks.ps1 help   ^(test, do ap luc, dong goi .exe^)
if not defined NO_PAUSE pause
exit /b 0
