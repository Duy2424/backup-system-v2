# Lệnh dùng trong buổi demo

Tất cả lệnh theo đúng thứ tự của [KICH_BAN_DEMO.md](KICH_BAN_DEMO.md). Lệnh là **PowerShell**, trừ khi ghi khác.
Luôn `cd` vào thư mục code trước. Cửa sổ ghi **(Admin)** thì mở PowerShell bằng *Run as administrator*.

Script demo nằm trong `demo\`:

| File | Làm gì |
|---|---|
| `demo\chay_demo.ps1` | Máy server: kiểm tra kho và `agent_config.txt`, mở 3 cửa sổ server / app quản trị / agent (Admin). `-KhoIp` bắt buộc; `-KhongApp`, `-KhongAgent` để bỏ bớt |
| `demo\tao_du_lieu.ps1` | Tạo thư mục demo: 40 file văn bản, file mồi `~bks_canary.txt`, **1 GB dữ liệu ngẫu nhiên**. Chạy lại để đưa thư mục về trạng thái sạch |
| `demo\gia_lap_ransomware.ps1` | Mã hoá 25 file thành `.locked`, thả thư tống tiền, sửa file mồi. Chỉ chạy trên thư mục do script trên tạo |
| `demo\mang\` | 9 cặp `check_N_*.bat` (xem) / `doi_N_*.bat` (đổi), `check_all.bat`, `doi_all.bat`, lấy từ repo cũ. Hướng dẫn: `demo\mang\README_TEST.txt` |

---

## 0. Biến dùng chung (dán vào mỗi cửa sổ PowerShell mới)

```powershell
cd "C:\BackupSystem"                     # thư mục chứa mã nguồn, sửa theo máy đang dùng
Set-ExecutionPolicy -Scope Process Bypass -Force   # cho chạy file .ps1 trong cửa sổ này
$env:PYTHONIOENCODING = "utf-8"
$IP_KHO = "192.168.1.x"                  # IP máy kho (ipconfig trên máy kho)
$IP_SERVER = "192.168.1.y"               # IP máy server (ipconfig trên máy server); thay số thật, đừng để chữ x / y
$PW     = "C:\backup-secrets\kho.txt"    # file mật khẩu kho, giống nhau ở 2 máy
$DATA   = "D:\DemoData"                  # thư mục dữ liệu demo
```

## 1. Cài đặt (cả 2 máy, làm 1 lần)

```powershell
.\install.bat
```
```powershell
.\install.bat console        # thêm trên máy chạy app quản trị
```

## 2. Máy KHO

```powershell
New-Item -ItemType Directory -Force C:\backup-secrets | Out-Null
Set-Content $PW "mot-mat-khau-kho-dai-va-kho-doan" -Encoding UTF8
.venv\Scripts\python -m core init --repo C:\kho-v2 --password-file $PW
```

(Admin) mở cổng 8080 chỉ cho máy server:
```powershell
New-NetFirewallRule -DisplayName "BackupSystem - Kho 8080 tu server" -Direction Inbound -Protocol TCP -LocalPort 8080 -RemoteAddress $IP_SERVER -Action Allow
```

Chạy kho, để cửa sổ mở suốt buổi:
```powershell
.venv\Scripts\python -m kho --kho C:\kho-v2 --host 0.0.0.0 --port 8080
```

## 3. Máy SERVER

Cách nhanh: một lệnh kiểm tra kho + `agent_config.txt`, rồi mở 3 cửa sổ server (đã đặt `BACKUP_KHO_URL`), app quản
trị, agent (Administrator, bấm **Yes** ở hộp thoại UAC). Thành phần nào đang chạy thì bỏ qua:
```powershell
powershell -ExecutionPolicy Bypass -File demo\chay_demo.ps1 -KhoIp $IP_KHO
```

Hoặc từng bước:

Kiểm tra tới được kho (phải có `initialized : True`):
```powershell
Invoke-RestMethod "http://${IP_KHO}:8080/health"
```

Cửa sổ 1, server (biến và lệnh chạy trên **cùng một dòng**):
```powershell
$env:BACKUP_KHO_URL = "http://${IP_KHO}:8080"; .venv\Scripts\python -m server
```

Cửa sổ 2, app quản trị (`http://127.0.0.1:5000`, tài khoản `admin`, mật khẩu ở `instance\admin_password.txt`):
```powershell
.venv\Scripts\python -m desktop
```

Kiểm tra cấu hình agent trước khi chạy:
```powershell
Select-String -Path agent\agent_config.txt -Pattern "^(SERVER_URL|AGENT_TOKEN|ENGINE|V2_)"
```

Cửa sổ 3 (Admin), agent:
```powershell
.venv\Scripts\python -m agent
```

## 4. Dữ liệu demo 1 GB (máy chạy agent, PowerShell thường)

```powershell
powershell -ExecutionPolicy Bypass -File demo\tao_du_lieu.ps1 -Dir $DATA -SizeGB 1
```

- Tạo `HopDong\` + `KeToan\` (40 file), `~bks_canary.txt`, `DuLieuLon\khoi_001.bin` … `khoi_010.bin` (100 MB mỗi file).
- Script dừng nếu ổ còn dưới (dung lượng cần + 2 GB), và từ chối thư mục đã có dữ liệu không do nó tạo.
- Muốn nhiều hơn: `-SizeGB 5`. Đổi cỡ khối: `-FileMB 250`.

Xem lại:
```powershell
Get-ChildItem $DATA -Recurse -File | Measure-Object Length -Sum | Select-Object Count, @{n="GB";e={[math]::Round($_.Sum/1GB,2)}}
```

> Dữ liệu ngẫu nhiên không nén, không trùng lặp được: lần sao lưu đầu gửi đủ ~1 GB (làm ở phần chuẩn bị).
> Lần sau, nếu không đổi gì, tác vụ báo `mẩu mới 0/…`. Đẩy 1 GB lên cloud cũng tốn vài phút: đẩy lần đầu trước giờ
> demo, lúc demo chỉ còn phần mới.

## 5. Sao lưu, xem kho

Sau khi bấm **Sao lưu ngay** trong app (nguồn `$DATA`, *Đưa vào kho tập trung*), xem kho lớn lên:
```powershell
Invoke-RestMethod "http://${IP_KHO}:8080/stats"
```

Sửa 1 file rồi sao lưu lại để thấy khử trùng lặp:
```powershell
Add-Content "$DATA\HopDong\hop_dong_1.txt" "Phu luc bo sung $(Get-Date)"
```

## 6. Kho chỉ cho thêm

Phải trả `405` kèm "Kho chỉ cho THÊM":
```powershell
curl.exe -i -X DELETE "http://${IP_KHO}:8080/snapshots/bat-ky"
```

## 7. Giả lập ransomware

```powershell
powershell -ExecutionPolicy Bypass -File demo\gia_lap_ransomware.ps1 -Dir $DATA
```

Biến thể **không đụng file mồi** (cổng chặn vẫn bắt nhờ tỉ lệ file bị mã hoá):
```powershell
powershell -ExecutionPolicy Bypass -File demo\gia_lap_ransomware.ps1 -Dir $DATA -GiuFileMoi
```

Cho khán giả xem thiệt hại:
```powershell
Get-ChildItem $DATA -Recurse -Filter *.locked | Select-Object -First 5 Name, Length
Get-Content "$DATA\DOC_NGAY_DE_LAY_LAI_DU_LIEU.txt"
```

Rồi bấm **Sao lưu ngay**: tác vụ phải thất bại với *Phát hiện bất thường*. Đã thử cả hai biến thể bằng `python -m core
backup`: đều bị chặn (mã thoát 4), bản sao cũ không đổi.

## 8. Khôi phục, kiểm tra lại

Sau khi khôi phục trong app (bản trước tấn công, tick *Xoá file thừa*):
```powershell
"locked: " + @(Get-ChildItem $DATA -Recurse -Filter *.locked).Count       # phải là 0
"txt   : " + @(Get-ChildItem $DATA -Recurse -Filter *.txt).Count          # 41
Get-Content "$DATA\~bks_canary.txt"                                       # chỉ còn 1 dòng gốc
```

Diễn tập lại mà không khôi phục (lúc tập trước buổi demo):
```powershell
powershell -ExecutionPolicy Bypass -File demo\tao_du_lieu.ps1 -Dir $DATA -SizeGB 1
```

## 9. Sao lưu và áp lại cấu hình mạng (bat)

Bộ script `demo\mang\` lấy từ repo cũ `backup-system` (`test-scripts\`): mỗi thành phần một cặp `check_N_*.bat` (in
thẳng kết quả lệnh Windows: `netsh`, `type hosts`, `net share`, `route print`…) và `doi_N_*.bat` (đổi sang giá trị
khác, cần Admin). Card mạng ở dòng `set ADAPTER=Ethernet` đầu file. Hướng dẫn: `demo\mang\README_TEST.txt`.
Cặp 10–12 (máy làm router, Wi-Fi, proxy) viết thêm cùng kiểu, repo cũ không có.

0. (Một lần, Admin) `demo\mang\tao_11_wifi.bat` → thêm mạng Wi-Fi test `DoiTestWifi` (mật khẩu `DoiTest123`,
   không tự kết nối) để bước 3 có cái mà xoá.
1. `demo\mang\check_all.bat` → xem cấu hình gốc.
2. App: **Sao lưu ngay** → **Toàn bộ** → sao lưu.
3. `demo\mang\doi_all.bat` → đổi 11 thành phần (bấm Yes ở UAC).
4. `demo\mang\check_all.bat` → thấy cấu hình đã đổi.
5. App: **Bản sao lưu** → bản ở bước 2 → **Khôi phục…** → tick **Áp lại cấu hình hệ thống** → **Khôi phục**.
6. `demo\mang\check_all.bat` → giống bước 1, trừ IPv6 (xem lưu ý).

Lưu ý (đọc từ mã `agent\network_advanced.py`, `agent\system_state.py`):

- Khôi phục gỡ share, route, portproxy có trên máy mà bản sao lưu không có: `DoiTestShare`, route `10.123.0.0/16`,
  portproxy cổng `9090` mất ở bước 6 (thư mục `C:\DoiTestShare` còn). IPv6 `2001:db8::99` và DNS IPv6 do
  `doi_4_ipv6.bat` đặt thì vẫn còn: card rút dây không có địa chỉ IPv6 trong bản sao lưu nên khôi phục bỏ qua IPv6
  của card đó. Gỡ ở mục 13.
- `doi_3_ipv4.bat`, `doi_4_ipv6.bat` đổi IP, DNS của card `ADAPTER`: đừng để là card đang nối mạng.
- File hosts được ghi đè bằng nội dung trong bản sao lưu; bản đang có được chép ra `hosts.bak` trước.
- Máy làm router: bước 3 bật forwarding IPv4 của card `ADAPTER` và `IPEnableRouter = 1`, bước 6 thấy lại
  `Disabled`, `0x0`. NAT, ARP tĩnh, route theo card thì khôi phục chỉ thêm mục thiếu.
- Wi-Fi: khôi phục thêm lại profile thiếu kèm mật khẩu (bước 6 thấy lại `DoiTestWifi`, Key Content `DoiTest123`),
  không xoá profile thừa.
- Proxy: `doi_12_proxy.bat` đặt proxy giả `10.0.0.123:3128` cho WinHTTP và người dùng nhưng không bật
  `ProxyEnable`. Agent và app gọi server bằng `requests`, thư viện này đọc proxy người dùng của Windows: bật proxy giả
  thì app và agent không tới được server để khôi phục.

## 10. Lật 1 bit trong kho (trên bản chép, máy kho)

```powershell
Copy-Item C:\kho-v2 D:\kho-thu -Recurse
$p = Get-ChildItem D:\kho-thu\packs -Recurse -File | Select-Object -First 1
$b = [IO.File]::ReadAllBytes($p.FullName); $b[100] = $b[100] -bxor 1; [IO.File]::WriteAllBytes($p.FullName, $b)
.venv\Scripts\python -m core check --repo D:\kho-thu --password-file $PW
```
`check` phải báo pack hỏng. Kho thật không bị đụng tới.

## 11. Cloud và dựng lại sau mất trắng

Sau **Dựng lại kho từ cloud…** vào `D:\kho-tu-cloud` (thư mục trống):
```powershell
.venv\Scripts\python -m core snapshots --repo D:\kho-tu-cloud --password-file $PW
```
```powershell
.venv\Scripts\python -m core check --repo D:\kho-tu-cloud --password-file $PW
```
Chạy hẳn thành kho ở cổng khác:
```powershell
.venv\Scripts\python -m kho --kho D:\kho-tu-cloud --port 8081
```

Không có Internet: chứng minh Object Lock trên S3 giả lập (cần `install.bat dev`):
```powershell
.\tasks.ps1 test -K cloud
```

## 12. Chứng minh bằng test tự động (tuỳ chọn)

```powershell
.\tasks.ps1 test -K "incident or kho_api"     # ransomware, kho từ chối xoá, lật bit
```
```powershell
.\tasks.ps1 test -K multi_machine             # giao việc đúng máy, khoá riêng từng máy
```

## 13. Dọn dẹp

(Admin) gỡ mục `demo\mang\doi_*.bat` còn sót (mục đã gỡ thì lệnh chỉ báo không tìm thấy):
```powershell
net share DoiTestShare /delete /y
Remove-Item C:\DoiTestShare
route delete 10.123.0.0
netsh interface portproxy delete v4tov4 listenaddress=0.0.0.0 listenport=9090
netsh interface ipv6 delete address "Ethernet" 2001:db8::99
netsh interface ipv6 set dnsservers name="Ethernet" source=dhcp
netsh interface ipv4 set interface "Ethernet" forwarding=disabled
reg add HKLM\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters /v IPEnableRouter /t REG_DWORD /d 0 /f
netsh wlan delete profile name="DoiTestWifi"
netsh winhttp reset proxy
Remove-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings' -Name ProxyServer, ProxyOverride
```
Xoá dữ liệu demo (kiểm tra lại đường dẫn trước khi chạy):
```powershell
Remove-Item $DATA, D:\TaiVe, D:\kho-thu, D:\kho-tu-cloud -Recurse -Force -ErrorAction SilentlyContinue
```
(Admin) gỡ rule tường lửa đã mở cho demo:
```powershell
Remove-NetFirewallRule -DisplayName "BackupSystem - Kho 8080 tu server"
```
Trên B2: xoá application key đã dùng. Đổi mật khẩu admin, xoá `instance\admin_password.txt`.
