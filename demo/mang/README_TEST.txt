============================================================
  SCRIPT TEST RESTORE  -  Moi test 2 file (doi + check)
============================================================
Moi thanh phan co 2 file, nhan (double-click) la chay ngay:

  doi_*.bat    : DOI trang thai hien tai sang mot gia tri KHAC.
  check_*.bat  : XEM trang thai hien tai (chi hien, khong sua gi).

------------------------------------------------------------
CACH TEST 1 THANH PHAN (vd IPv4):
------------------------------------------------------------
  1. Nhan  check_3_ipv4.bat   -> xem IP hien tai (vd .2). Day la trang thai goc.
  2. App quan tri: "Sao luu ngay" -> "Toan bo", doi xong.   (ban sao luu giu trang thai goc)
  3. Nhan  doi_3_ipv4.bat     -> IP doi sang 192.168.10.50.
  4. Nhan  check_3_ipv4.bat   -> xac nhan da doi (thay .50).
  5. App quan tri: "Ban sao luu" -> ban vua tao -> "Khoi phuc..." -> tick
     "Ap lai cau hinh he thong" -> "Khoi phuc", doi xong.
  6. Nhan  check_3_ipv4.bat   -> neu IP ve lai trang thai goc => RESTORE DUNG.

Tom lai: check (xem goc) -> backup -> doi -> restore -> check (xem da ve goc chua).

------------------------------------------------------------
DANH SACH FILE (12 cap):
------------------------------------------------------------
  Firewall 3 profile    doi_1_firewall_all.bat        check_1_firewall_all.bat
  Firewall tung profile doi_2_firewall_perprofile.bat check_2_firewall_perprofile.bat
  Card mang IPv4        doi_3_ipv4.bat                check_3_ipv4.bat
  Card mang IPv6        doi_4_ipv6.bat                check_4_ipv6.bat
  Hosts file           doi_5_hosts.bat               check_5_hosts.bat
  SMB share            doi_6_shares.bat              check_6_shares.bat
  Persistent route     doi_7_route.bat               check_7_route.bat
  Port proxy           doi_8_portproxy.bat           check_8_portproxy.bat
  Windows Defender     doi_9_defender.bat            check_9_defender.bat
  May lam router        doi_10_router.bat             check_10_router.bat
  Wi-Fi profile         doi_11_wifi.bat               check_11_wifi.bat
  Proxy                 doi_12_proxy.bat              check_12_proxy.bat

------------------------------------------------------------
LUU Y:
------------------------------------------------------------
  - Cac file doi_*.bat can chay bang quyen ADMINISTRATOR
    (chuot phai -> Run as administrator). Neu nhan thuong se bao loi.
  - Chay tren may AGENT (Win Server 2012 R2).
  - Rieng doi_3 (IPv4) va doi_4 (IPv6): doi IP co the rot RDP -> chay
    tren MAN HINH VM (console VMware). IP moi van cung subnet voi
    server (.1) nen agent van len duoc server.
  - Mo file sua bien dau file neu can:
       set ADAPTER=Ethernet   (ten card - xem bang lenh ipconfig)
  - doi_9 (Defender): neu Tamper Protection bat thi Windows chan lenh,
    vao Windows Security tat Tamper Protection truoc.
  - doi_10 (May lam router): bat IP forwarding IPv4 cua card ADAPTER + IPEnableRouter = 1.
  - doi_11 (Wi-Fi) xoa profile test "DoiTestWifi": nhan tao_11_wifi.bat 1 lan
    TRUOC khi backup de tao no (mat khau DoiTest123, khong tu ket noi).
  - doi_12 (Proxy): dat proxy gia 10.0.0.123:3128 nhung KHONG bat ProxyEnable
    (bat len thi agent va app khong goi duoc server).

------------------------------------------------------------
MUON DEMO "TOAN BO" 1 LUOT  (NHAN 1 LAN):
------------------------------------------------------------
  Da gop san 2 file tong, chay het 11 thanh phan trong 1 lan nhan:

    check_all.bat : XEM trang thai tat ca (chi hien, khong sua, khong can admin).
    doi_all.bat   : DOI trang thai tat ca. Tu xin quyen Administrator (UAC) khi
                    nhan -> bam "Yes". IPv4/IPv6 de o CUOI nen neu rot RDP thi
                    9 thanh phan kia van da doi xong.

  Quy trinh demo nhanh:
    0. Nhan  tao_11_wifi.bat -> tao Wi-Fi test (1 lan, bam Yes neu hoi Admin).
    1. Nhan  check_all.bat   -> xem trang thai GOC.
    2. App quan tri: "Sao luu ngay" -> "Toan bo", doi xong.
    3. Nhan  doi_all.bat     -> doi het 11 thanh phan (bam Yes o UAC).
    4. App quan tri: "Ban sao luu" -> ban vua tao -> "Khoi phuc..." -> tick
       "Ap lai cau hinh he thong" -> "Khoi phuc", doi xong.
    5. Nhan  check_all.bat   -> tat ca ve goc => RESTORE DUNG.

  (Van con 12 cap doi_*/check_* rieng le neu muon test tung thanh phan.)
============================================================
