@echo off
rem Mo app quan tri Backup Console, khong hien cua so dong lenh.
rem Muon dien san dia chi server: start_console.bat --server http://may-chu.tailnet.ts.net:5000
cd /d "%~dp0.."
set PYW=pythonw
if exist ".venv\Scripts\pythonw.exe" set PYW=.venv\Scripts\pythonw.exe
start "" %PYW% -m desktop %*
