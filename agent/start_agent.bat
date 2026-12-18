@echo off
title BACKUP AGENT
echo BACKUP SYSTEM - AGENT
echo Can chay bang quyen Administrator (khoi phuc IP/firewall can quyen nay).
echo.
echo Truoc khi chay: app quan tri ^> May tram ^> "Them may" ^> Tao ma dang ky, chep
echo SERVER_URL=... va AGENT_TOKEN=^<ma dang ky^> vao agent\agent_config.txt (agent tu xoa ma sau khi dang ky)
echo Dung agent: dong cua so nay hoac Ctrl+C
echo.

cd /d "%~dp0.."
set PY=python
if exist ".venv\Scripts\python.exe" set PY=.venv\Scripts\python.exe
%PY% -m agent
pause
