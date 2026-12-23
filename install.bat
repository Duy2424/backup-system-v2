@echo off
title BACKUP SYSTEM - Cai dat
rem Cai moi truong Python (.venv) theo vai tro cua may:
rem   install.bat            may chu (server, kho) hoac may tram (agent)
rem   install.bat console    may quan tri: them app desktop Backup Console (PySide6)
rem   install.bat dev        may phat trien: them PyInstaller de dong goi .exe
rem Goi tu script khac thi dat NO_PAUSE=1 de cuoi cung khong dung lai cho bam phim.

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

rem fastcdc chi co goi dung san cho Python 64-bit den 3.12, ban khac thi pip hong giua chung
set "HOP=import sys; sys.exit(sys.version_info[:2] not in ((3, 11), (3, 12)) or sys.maxsize < 2**32)"

rem Uu tien lenh py (co san khi cai Python tu python.org), khong co thi dung python tren PATH
set PYBOOT=
py -3.11 -c "%HOP%" > nul 2>&1 && set "PYBOOT=py -3.11"
if not defined PYBOOT (
    python -c "%HOP%" > nul 2>&1 && set "PYBOOT=python"
)
if not defined PYBOOT (
    echo [LOI] Phan mem can Python 3.11 ban 64-bit, may nay chua co. Cai tai
    echo       https://www.python.org/downloads/release/python-3119/
    goto :end_fail
)
%PYBOOT% --version

rem .venv cu khong chay duoc nua khi Python goc da go hoac cai lai cho khac, luc do tao moi
.venv\Scripts\python.exe -c "%HOP%" > nul 2>&1 && goto :libs
echo [1/2] Tao moi truong ao .venv ...
%PYBOOT% -m venv --clear .venv || goto :fail

:libs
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
echo       tren may co mang, chep thu muc "wheels" sang day roi chay lai. Goi tai san chi hop voi Python 3.11.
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
if /i "%ROLE%"=="dev" echo    powershell -ExecutionPolicy Bypass -File deploy\build_desktop.ps1 -Agent   ^(dong goi .exe^)
if not defined NO_PAUSE pause
exit /b 0
