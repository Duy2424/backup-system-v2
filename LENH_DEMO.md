# Lệnh dùng trong buổi demo

Tất cả lệnh theo đúng thứ tự của [KICH_BAN_DEMO.md](KICH_BAN_DEMO.md). Lệnh là **PowerShell**, trừ khi ghi khác.
Luôn `cd` vào thư mục code trước. Cửa sổ ghi **(Admin)** thì mở PowerShell bằng *Run as administrator*.

Script demo nằm trong `demo\`:

| File | Làm gì |
|---|---|
| `demo\tao_du_lieu.ps1` | Tạo thư mục demo: 40 file văn bản, file mồi `~bks_canary.txt`, **1 GB dữ liệu ngẫu nhiên**. Chạy lại để đưa thư mục về trạng thái sạch |
| `demo\gia_lap_ransomware.ps1` | Mã hoá 25 file thành `.locked`, thả thư tống tiền, sửa file mồi. Chỉ chạy trên thư mục do script trên tạo |
| `demo\mang_demo.bat` | Kiểm tra / tạo / phá 4 mục mạng demo (hosts, share SMB, route, portproxy) để diễn tập áp lại cấu hình |
| `demo\mang\` | 11 cặp `check_NN_*.bat` / `doi_NN_*.bat`, `check_all.bat`, `doi_all.bat`, `chuan_bi.bat`, `don_dep.bat`: kiểm tra và đổi **toàn bộ** cấu hình mạng để demo áp lại cả 11 thành phần. Hướng dẫn: `demo\mang\README_TEST.txt` |

---

## 0. Biến dùng chung (dán vào mỗi cửa sổ PowerShell mới)

```powershell
cd "C:\Users\Admin\Desktop\backup-system-v2-main"
$env:PYTHONIOENCODING = "utf-8"
$IP_KHO = "192.168.1.x"                  # IP máy kho (ipconfig trên máy kho)
$IP_SERVER = "192.168.1.y"               # IP máy server (ipconfig trên máy server); thay số thật, đừng để chữ x / y
$PW     = "C:\backup-secrets\kho.txt"    # file mật khẩu kho, giống nhau ở 2 máy
$DATA   = "D:\DemoData"                  # thư mục dữ liệu demo (ổ C chỉ còn ~8 GB trống)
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

`demo\mang_demo.bat` chỉ đụng 4 mục vô hại, không đổi IP, DNS, tường lửa, Defender:

| Mục | Giá trị demo |
|---|---|
| File hosts | `10.254.254.10 kho-demo.local` |
| Thư mục chia sẻ | `BKS_Demo` → `D:\DemoData\ChiaSe`, chỉ người chạy script được đọc |
| Định tuyến tĩnh | `10.254.254.0/24` qua default gateway, persistent (dải không ai dùng) |
| Port proxy | `127.0.0.1:15000 → 127.0.0.1:5000`, chỉ nghe loopback |

Lệnh (có thể chạy trong PowerShell hoặc Command Prompt; `kiemtra` không cần Admin, các lệnh khác cần):

```powershell
demo\mang_demo.bat kiemtra
```
```powershell
demo\mang_demo.bat tao
```
```powershell
demo\mang_demo.bat pha
```
```powershell
demo\mang_demo.bat don
```

Gõ `demo\mang_demo.bat` không kèm tham số để mở menu. Thư mục share lấy từ biến `DEMO_DIR` nếu có
(`$env:DEMO_DIR = $DATA` trước khi chạy).

Trình tự trên máy chạy agent:

1. (Admin) `demo\mang_demo.bat tao` → 4 dòng `[CO]`.
2. App: **Sao lưu ngay** → **Bỏ chọn** → chỉ tick *File hosts*, *Thư mục chia sẻ*, *Định tuyến tĩnh*, *Port proxy* →
   sao lưu. Bản này chỉ chứa 4 mục đó, nên lúc áp lại chỉ 4 mục đó bị ghi.
3. (Admin) `demo\mang_demo.bat pha` → 4 dòng `[THIEU]`. Chứng minh tên miền nội bộ đã mất:
   ```powershell
   [System.Net.Dns]::GetHostAddresses("kho-demo.local")    # báo lỗi không tìm thấy
   ```
4. App: **Bản sao lưu** → bản ở bước 2 → **Khôi phục…** → tick **Áp lại cấu hình hệ thống** → **Chạy thử** →
   **Khôi phục**.
5. Kiểm tra:
   ```powershell
   demo\mang_demo.bat kiemtra
   ```
   ```powershell
   [System.Net.Dns]::GetHostAddresses("kho-demo.local")    # 10.254.254.10
   ```
6. (Admin) sau buổi demo: `demo\mang_demo.bat don`.

Lưu ý khi chọn mục để áp lại (đọc từ mã `agent\network_advanced.py`, `agent\system_state.py`):

- ***Tường lửa*: chỉ an toàn từ nhánh `fix/ap-lai-rule-tuong-lua` trở đi.** Bản cũ tạo lại rule mà bỏ mất chương
  trình, IP nguồn, profile: rule "cho `python.exe` vào" thành "cho mọi chương trình vào qua TCP". Bản sửa giữ đủ phạm
  vi, bỏ qua rule không tạo lại chính xác được, và bỏ qua toàn bộ rule trong bản sao lưu chụp bằng agent cũ (phải sao
  lưu lại). Mục này còn đặt lại trạng thái bật/tắt của 3 profile, nên vẫn không cần đưa vào demo.
- **Share được tạo lại với quyền mặc định của `net share`** (Everyone đọc), vì bản sao lưu không lưu quyền share.
  Sau bước 4, `BKS_Demo` rộng quyền hơn lúc tạo; nhớ chạy `don`.
- *IPv4 / IPv6* đổi IP, DNS của card đang dùng: không tick trên máy đang demo.
- File hosts được ghi đè bằng nội dung trong bản sao lưu; bản đang có được chép ra `hosts.bak` trước.

### Toàn bộ 11 thành phần (`demo\mang\`)

Mỗi thành phần có một file `check_NN_*.bat` (chỉ đọc, không cần Admin) và một file `doi_NN_*.bat` (tự xin quyền
Admin). Chế độ an toàn: IPv4/IPv6, forwarding, ARP chỉ đổi trên card demo đang rút dây (`set "CARD=Ethernet"` trong
`demo\mang\_cau_hinh.bat`); tường lửa chỉ đổi profile không card nào dùng; share, route, portproxy, Wi-Fi, NAT chỉ
xoá mục demo. Chi tiết từng file: `demo\mang\README_TEST.txt`.

1. (Admin) `demo\mang\chuan_bi.bat` → tạo mục demo, cuối cùng lưu **mốc** (`check_all.bat moc`).
2. App: **Sao lưu ngay** → **Toàn bộ** → sao lưu.
3. (Admin) `demo\mang\doi_all.bat` → đổi 11 thành phần.
4. `demo\mang\check_all.bat` → các dòng `[KHAC MOC]` kèm chi tiết khác biệt.
5. App: **Bản sao lưu** → bản ở bước 2 → **Khôi phục…** → tick **Áp lại cấu hình hệ thống** → **Chạy thử** →
   **Khôi phục**.
6. `demo\mang\check_all.bat` → `11 giong moc, 0 khac moc`.
7. (Admin) sau buổi demo: `demo\mang\don_dep.bat` (trả cấu hình thật về như trước demo, kể cả khi bước 5 lỗi).

Áp lại *IPv4 / IPv6* ghi lại cấu hình của **mọi** card trong bản sao lưu, không chỉ card demo: an toàn khi card đang
dùng nhận IP qua DHCP, hoặc bản sao lưu vừa chụp trên cùng mạng. Tamper Protection bật thì Defender không đổi được
(`doi_11` báo `[BI CHAN]`).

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

(Admin) gỡ 4 mục mạng demo:
```powershell
demo\mang_demo.bat don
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
