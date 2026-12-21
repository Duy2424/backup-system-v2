============================================================
  DEMO MANG v2 - kiem tra va doi TOAN BO cau hinh mang
============================================================
Moi thanh phan co 2 file, nhan dup (double-click) la chay:

  check_NN_*.bat : XEM trang thai hien tai (chi doc, khong can admin).
  doi_NN_*.bat   : DOI sang gia tri KHAC. Tu xin quyen Administrator
                   (bam Yes o hop thoai UAC).

  check_all.bat  : xem ca 11 thanh phan, roi SO VOI MOC
                   ([GIONG MOC] / [KHAC MOC] + chi tiet khac biet).
  doi_all.bat    : doi ca 11 thanh phan trong 1 lan nhan.

  chuan_bi.bat   : tao cac muc demo vo hai + luu MOC. Chay NGAY TRUOC
                   khi sao luu.
  don_dep.bat    : xoa muc demo, tra cau hinh that ve nhu truoc demo.

------------------------------------------------------------
DEMO TOAN BO 1 LUOT:
------------------------------------------------------------
  0. Agent chay bang quyen Administrator (agent\start_agent.bat).
  1. Nhan  chuan_bi.bat   -> tao muc demo, cuoi cung tu luu MOC.
  2. App: Sao luu ngay -> may nay -> bam "Toan bo" (hoac "Chi cau hinh
     mang" roi tick them Windows Defender) -> sao luu, doi xong.
  3. Nhan  doi_all.bat    -> doi 11 thanh phan.
  4. Nhan  check_all.bat  -> cac dong [KHAC MOC] + chi tiet.
  5. App: Ban sao luu -> ban vua tao -> Khoi phuc... -> tick
     "Ap lai cau hinh he thong" -> Chay thu -> Khoi phuc.
  6. Nhan  check_all.bat  -> "11 giong moc, 0 khac moc" = KHOI PHUC DUNG.
  7. Xong buoi demo: nhan  don_dep.bat.

  Test tung thanh phan: o buoc 3 dung doi_NN thay cho doi_all, buoc 4/6
  dung check_NN hoac van check_all (so ca 11 voi MOC).

  MOC phai luu NGAY TRUOC khi sao luu: doi sang mang Wi-Fi khac thi IP,
  DNS cua card Wi-Fi doi theo va check_all bao [KHAC MOC] o 01/02.
  Luu lai MOC:  check_all.bat moc

------------------------------------------------------------
11 CAP (theo thu tu trong app):
------------------------------------------------------------
  01 IPv4             doi: card demo -> 192.168.250.10/24, DNS 1.1.1.1, 1.0.0.1
  02 IPv6             doi: DNS IPv6 card demo -> 2606:4700:4700::1111
  03 Tuong lua        doi: profile KHONG card nao dung -> TAT, AllowInbound
  04 File hosts       doi: xoa kho-demo.local, them doi-test.local
  05 Thu muc chia se  doi: xoa share BKS_Demo
  06 Dinh tuyen tinh  doi: xoa persistent route 10.254.254.0/24
  07 Port proxy       doi: xoa 127.0.0.1:15000 -> 127.0.0.1:5000
  08 May lam router   doi: bat forwarding card demo, IPEnableRouter = 1,
                           xoa ARP tinh, route IPv6 va NAT demo
  09 Wi-Fi            doi: xoa profile BKS-Demo-WiFi
  10 Proxy            doi: WinHTTP proxy 127.0.0.1:3128; proxy nguoi
                           dung ghi server nhung van TAT
  11 Defender         doi: dao real-time (bat <-> tat)

  Muc demo do chuan_bi.bat tao (doi_*.bat xoa, app tao lai):
    hosts 10.254.254.10 kho-demo.local, share BKS_Demo, route
    10.254.254.0/24, portproxy 127.0.0.1:15000, tren card demo: IPv6
    2001:db8:250::10/64 + DNS 2001:4860:4860::8888, route IPv6
    2001:db8:254::/64, ARP tinh 192.168.250.99; NAT BKS_Demo_NAT;
    Wi-Fi BKS-Demo-WiFi (SSID khong ton tai, ket noi thu cong, mat khau
    gia). Cung gia tri voi demo\mang_demo.bat.

------------------------------------------------------------
CHE DO AN TOAN (khong lam mat mang):
------------------------------------------------------------
  - IPv4 / IPv6 / forwarding / ARP chi doi tren CARD DEMO, mac dinh
    "Ethernet", va card do phai DANG RUT DAY. Card dang ket noi thi
    file bao [BO QUA]. Doi card: sua  set "CARD=..."  trong _cau_hinh.bat.
  - Tuong lua: chi doi profile khong card nao dang dung (may dung Wi-Fi
    Public + Tailscale Private thi chi doi Domain).
  - Proxy nguoi dung dang bat thi giu nguyen. WinHTTP proxy thi co doi:
    Windows Update va dich vu dung WinHTTP khong ra Internet cho den khi
    khoi phuc / don_dep. Trinh duyet va app van chay.
  - Share / route / portproxy / Wi-Fi / ARP / NAT: chi xoa muc demo.
    Muc that cua may khong bi xoa.
  - Lan dau moi doi_*.bat (va chuan_bi.bat) luu trang thai goc vao
    ket_qua\goc\. don_dep.bat dung no de tra lai, ke ca khi app khoi
    phuc loi.

------------------------------------------------------------
LUU Y:
------------------------------------------------------------
  - Defender: Tamper Protection bat thi Windows chan ca script lan app,
    doi_11 bao [BI CHAN]. Muon demo muc nay: tat Tamper Protection trong
    Windows Security truoc. Tat real-time = may khong duoc bao ve cho
    den khi khoi phuc / don_dep.
  - IPEnableRouter chi co hieu luc sau khi khoi dong lai: DUNG khoi dong
    lai may giua doi va khoi phuc / don_dep.
  - App chi tao lai cai THIEU (share, route, portproxy, Wi-Fi, ARP, NAT),
    khong xoa cai THUA, khong go dia chi IPv6 them tay, va chi chup 100
    ten rule tuong lua dau. Vi vay doi_*.bat chi XOA muc demo va doi
    nhung gia tri app ghi lai duoc.
  - Share duoc app tao lai voi quyen mac dinh (Everyone doc), rong hon
    luc chuan_bi tao: nho chay don_dep.bat.
  - Khi ap lai IPv4 / IPv6, app ghi lai cau hinh cua MOI card trong ban
    sao luu (Wi-Fi, Tailscale...); card DHCP thi khong doi gi.
  - Wi-Fi: agent phai chay quyen Administrator thi ban sao luu moi co
    mat khau.
  - NAT can WinNAT (Hyper-V / Containers). Windows Home khong co: bo qua.
  - Ket qua check_all: ket_qua\lan_cuoi, MOC: ket_qua\moc (git bo qua).
============================================================
