@echo off
rem ==========================================================================================
rem  Doi TOAN BO 11 thanh phan mang sang gia tri KHAC, de thu khoi phuc bang app.
rem  Goi lan luot doi_01 ... doi_11. Tu xin quyen Administrator (bam Yes o UAC).
rem ==========================================================================================
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0_cau_hinh.bat"
title DOI ALL - Doi toan bo 11 thanh phan mang
call "%~dp0_admin.bat" "%~f0" || exit /b

echo ############################################################
echo #  DOI ALL - doi 11 thanh phan sang gia tri KHAC de thu khoi phuc
echo #  Che do an toan: khong dong toi card dang ra Internet, profile
echo #  tuong lua dang dung va proxy cua trinh duyet.
echo #  Card demo: %CARD%
echo ############################################################
if not exist "%KQ%\moc\check_01_ipv4.txt" echo [CANH BAO] Chua co MOC: nen chay chuan_bi.bat va sao luu bang app TRUOC.
for %%n in (%DS%) do call :mot %%n

echo.
echo ############################################################
echo #  XONG. Tiep theo:
echo #   1. check_all.bat   -^> thay cac dong [KHAC MOC]
echo #   2. App: Ban sao luu -^> ban vua tao -^> Khoi phuc... -^> tick
echo #      "Ap lai cau hinh he thong" -^> Chay thu -^> Khoi phuc
echo #   3. check_all.bat   -^> "11 giong moc, 0 khac moc" = khoi phuc dung
echo #  Xong buoi demo: don_dep.bat
echo ############################################################
pause
exit /b 0

:mot
echo.
call "%~dp0doi_%1.bat" nopause
exit /b 0
