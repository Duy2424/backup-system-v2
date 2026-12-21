@echo off
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0_cau_hinh.bat"
title DOI 04 - File hosts
call "%~dp0_admin.bat" "%~f0" || exit /b
echo ===== [04] DOI file hosts: xoa %HOST_NAME%, them %HOST_DOI% =====
%MANG% -Lam goc -Muc hosts
findstr /i /c:"%HOST_NAME%" "%HOSTS%" >nul 2>&1
if errorlevel 1 goto chua_co
echo Xoa dong %HOST_IP% %HOST_NAME%
findstr /i /v /c:"%HOST_NAME%" "%HOSTS%" > "%TEMP%\bks_hosts.tmp"
copy /y "%TEMP%\bks_hosts.tmp" "%HOSTS%" >nul
del "%TEMP%\bks_hosts.tmp"
goto them

:chua_co
echo [CANH BAO] hosts chua co %HOST_NAME%: chay chuan_bi.bat truoc khi sao luu.

:them
findstr /i /c:"%HOST_DOI%" "%HOSTS%" >nul 2>&1 && goto xem
echo Them dong %HOST_DOI_IP% %HOST_DOI%
>>"%HOSTS%" echo(
>>"%HOSTS%" echo %HOST_DOI_IP% %HOST_DOI%

:xem
ipconfig /flushdns >nul
echo --- Sau khi doi:
%MANG% -Lam doc -Muc hosts

if /i not "%~1"=="nopause" pause
exit /b 0
