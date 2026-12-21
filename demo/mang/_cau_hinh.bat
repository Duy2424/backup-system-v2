@echo off
rem ==========================================================================================
rem  Bien dung chung cho moi file trong demo\mang (check_*, doi_*, chuan_bi, don_dep).
rem  SUA O DAY neu may khac.
rem ==========================================================================================

rem Card dung de doi IPv4 / IPv6 / forwarding / ARP tinh. Phai la card DANG RUT DAY, khong phai card
rem ra Internet: card dang ket noi thi doi_*.bat bao [BO QUA]. Xem ten card: netsh interface show interface
set "CARD=Ethernet"

rem --- Muc demo do chuan_bi.bat tao, doi_*.bat xoa, app tao lai (hosts/share/route/portproxy giong mang_demo.bat)
set "HOST_NAME=kho-demo.local"
set "HOST_IP=10.254.254.10"
set "SHARE=BKS_Demo"
set "ROUTE_NET=10.254.254.0"
set "ROUTE_MASK=255.255.255.0"
set "ROUTE_PREFIX=10.254.254.0/24"
set "PP_PORT=15000"
set "PP_TO_PORT=5000"
set "V6_ADDR=2001:db8:250::10"
set "V6_PREFIX=64"
set "V6_DNS=2001:4860:4860::8888"
set "V6_ROUTE=2001:db8:254::/64"
set "V6_NEXTHOP=2001:db8:250::1"
set "ARP_IP=192.168.250.99"
set "ARP_MAC=02-42-ac-fa-00-63"
set "NAT_NAME=BKS_Demo_NAT"
set "NAT_PREFIX=192.168.251.0/24"
set "WIFI_NAME=BKS-Demo-WiFi"

rem --- Gia tri doi_*.bat dat vao
set "HOST_DOI=doi-test.local"
set "HOST_DOI_IP=10.254.254.66"
set "DOI_V4_IP=192.168.250.10"
set "DOI_V4_MASK=255.255.255.0"
set "DOI_V4_DNS1=1.1.1.1"
set "DOI_V4_DNS2=1.0.0.1"
set "DOI_V6_DNS=2606:4700:4700::1111"
set "DOI_PROXY=127.0.0.1:3128"

rem --- Duong dan, lenh
set "HOSTS=%SystemRoot%\System32\drivers\etc\hosts"
set "IE_KEY=HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings"
set "KQ=%~dp0ket_qua"
set "GOC=%~dp0ket_qua\goc"
set "MANG=powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0_mang.ps1""
set "DS=01_ipv4 02_ipv6 03_tuong_lua 04_hosts 05_chia_se 06_dinh_tuyen 07_portproxy 08_router 09_wifi 10_proxy 11_defender"

if defined DEMO_DIR (
    set "SHARE_DIR=%DEMO_DIR%\ChiaSe"
) else if exist "D:\" (
    set "SHARE_DIR=D:\DemoData\ChiaSe"
) else (
    set "SHARE_DIR=C:\DemoData\ChiaSe"
)
exit /b 0
