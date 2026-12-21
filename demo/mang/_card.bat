@echo off
rem Card demo (CARD trong _cau_hinh.bat) co dung duoc khong: tra ve 0 neu dung duoc, 1 kem ly do neu khong.
rem Che do an toan: chi doi card DANG RUT DAY, de may khong mat mang.
set "BKS_CARD="
for /f "usebackq delims=" %%s in (`%MANG% -Lam card`) do set "BKS_CARD=%%s"
if "%BKS_CARD%"=="OK" exit /b 0
if "%BKS_CARD%"=="DANG_DUNG" goto dang_dung
if "%BKS_CARD%"=="TAT" goto tat
echo [BO QUA] Khong thay card "%CARD%". Xem ten card bang lenh: netsh interface show interface
echo          roi sua dong  set "CARD=..."  trong _cau_hinh.bat
exit /b 1

:dang_dung
echo [BO QUA] Card "%CARD%" dang ket noi. Che do an toan chi doi card DANG RUT DAY de khong mat mang.
echo          Sua dong  set "CARD=..."  trong _cau_hinh.bat sang card khong dung.
exit /b 1

:tat
echo [BO QUA] Card "%CARD%" dang bi tat - Disabled. Bat card len, khong can cam day.
exit /b 1
