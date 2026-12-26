@echo off
title BACKUP SERVER
echo BACKUP SYSTEM - SERVER (API + kho)
echo Lan dau chay: mat khau admin mac dinh duoc in ra ben duoi,
echo dang nhap xong hay doi mat khau.
echo.
echo Tu laptop: mo app quan tri, dia chi server http://^<IP Tailscale cua PC^>:5000
echo Dung server: dong cua so nay hoac Ctrl+C
echo.

cd /d "%~dp0.."
set PY=python
if exist ".venv\Scripts\python.exe" set PY=.venv\Scripts\python.exe
%PY% -m server %*
pause
