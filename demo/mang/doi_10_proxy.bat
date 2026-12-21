@echo off
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0_cau_hinh.bat"
title DOI 10 - Proxy
call "%~dp0_admin.bat" "%~f0" || exit /b
echo ===== [10] DOI proxy: WinHTTP va proxy nguoi dung =====
%MANG% -Lam goc -Muc proxy
echo WinHTTP proxy -^> %DOI_PROXY%, bo qua dia chi noi bo
netsh winhttp set proxy proxy-server="%DOI_PROXY%" bypass-list="<local>;127.0.0.1;localhost"

reg query "%IE_KEY%" /v ProxyEnable 2>nul | findstr /r /c:"REG_DWORD *0x1\>" >nul
if not errorlevel 1 goto user_dang_bat
echo Proxy nguoi dung: ghi ProxyServer = %DOI_PROXY% nhung VAN TAT, trinh duyet khong mat mang
reg add "%IE_KEY%" /v ProxyServer /t REG_SZ /d "%DOI_PROXY%" /f >nul
reg add "%IE_KEY%" /v ProxyOverride /t REG_SZ /d "<local>" /f >nul
goto xem

:user_dang_bat
echo [BO QUA] Proxy nguoi dung dang bat: giu nguyen de khong mat mang.

:xem
echo --- Sau khi doi:
netsh winhttp show proxy
%MANG% -Lam doc -Muc proxy
echo Luu y: Windows Update va dich vu dung WinHTTP khong ra Internet cho den khi khoi phuc hoac don_dep.bat.

if /i not "%~1"=="nopause" pause
exit /b 0
