@echo off
rem ==========================================================================================
rem  Kiem tra TOAN BO 11 thanh phan mang (chi doc, khong can Administrator) va so voi MOC.
rem
rem    check_all.bat        chay 11 file check_NN, in ra, so voi MOC
rem                         (chua co MOC thi luu lan nay lam MOC)
rem    check_all.bat moc    chay va luu lan nay lam MOC (trang thai ngay truoc khi sao luu)
rem
rem  Ket qua lan chay: ket_qua\lan_cuoi\   MOC: ket_qua\moc\
rem ==========================================================================================
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0_cau_hinh.bat"
title CHECK ALL - Kiem tra toan bo cau hinh mang
set "MOC=%KQ%\moc"
set "NOW=%KQ%\lan_cuoi"
set "LUU_MOC="
if /i "%~1"=="moc" set "LUU_MOC=1"
if not exist "%MOC%\check_01_ipv4.txt" set "LUU_MOC=1"
if exist "%NOW%\" rd /s /q "%NOW%"
md "%NOW%" 2>nul
if not exist "%NOW%\" goto loi_thu_muc

echo ############################################################
echo #  CHECK ALL - 11 thanh phan mang (chi doc, khong sua gi)
echo #  Card demo: %CARD%
echo ############################################################
for %%n in (%DS%) do call :chay %%n
echo ############################################################
if defined LUU_MOC goto luu_moc
call :so_sanh
goto ket_thuc

:luu_moc
if exist "%MOC%\" rd /s /q "%MOC%"
md "%MOC%"
copy /y "%NOW%\*.txt" "%MOC%\" >nul
echo #  Da luu trang thai nay lam MOC: ket_qua\moc
echo #  Tiep theo: sao luu bang app, roi chay doi_all.bat hoac doi_NN.bat
echo ############################################################
goto ket_thuc

:loi_thu_muc
echo Khong tao duoc thu muc ket qua: %NOW%

:ket_thuc
pause
exit /b 0

rem ------------------------------------------------------------------------------------------
:chay
call "%~dp0check_%1.bat" nopause > "%NOW%\check_%1.txt" 2>&1
type "%NOW%\check_%1.txt"
echo.
exit /b 0

:so_sanh
set /a GIONG=0, KHAC=0
for %%t in ("%MOC%\check_01_ipv4.txt") do echo #  SO VOI MOC - luu luc %%~tt:
for %%n in (%DS%) do call :so1 %%n
echo #  Tong: %GIONG% giong moc, %KHAC% khac moc
echo ############################################################
if %KHAC%==0 exit /b 0
echo.
echo CHI TIET KHAC BIET - moi muc: phan "moc" la luc truoc, phan "lan_cuoi" la bay gio
pushd "%KQ%"
for %%n in (%DS%) do call :chi_tiet %%n
popd
exit /b 0

:so1
fc "%MOC%\check_%1.txt" "%NOW%\check_%1.txt" >nul 2>&1
if errorlevel 1 goto so1_khac
set /a GIONG+=1
echo #    [GIONG MOC] %1
exit /b 0
:so1_khac
set /a KHAC+=1
echo #    [KHAC MOC]  %1
exit /b 0

:chi_tiet
fc "moc\check_%1.txt" "lan_cuoi\check_%1.txt" >nul 2>&1
if not errorlevel 1 exit /b 0
echo.
echo ----- %1 -----
fc /n "moc\check_%1.txt" "lan_cuoi\check_%1.txt" | findstr /v /b /c:"Comparing files"
exit /b 0
