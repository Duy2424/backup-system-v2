@echo off
rem Goi:  call "%~dp0_admin.bat" "%~f0" || exit /b
rem Da co quyen Administrator: tra ve 0. Chua co: mo lai file goi bang quyen Administrator (hop thoai UAC,
rem bam Yes) roi tra ve 1 de file goi thoat.
net session >nul 2>&1 && exit /b 0
echo Can quyen Administrator: dang mo cua so moi, bam Yes o hop thoai UAC...
set "BKS_FILE=%~1"
powershell -NoProfile -Command "Start-Process -FilePath $env:BKS_FILE -Verb RunAs"
if errorlevel 1 (
    echo Khong nang quyen duoc. Chuot phai file -^> Run as administrator.
    pause
)
exit /b 1
