# Giải pháp Backup toàn diện và hiệu quả cho doanh nghiệp

Đồ án chuyên ngành Mạng máy tính, Trường Đại học Công nghệ TP.HCM (HUTECH).
Phát triển tiếp từ đồ án cơ sở của Đỗ Hồng Anh Duy (MSSV 2380603083, lớp 23DTHC3, GVHD Nguyễn Văn Cẩn).

Hệ thống sao lưu kiểu server - agent cho doanh nghiệp nhỏ. Ngoài file, hệ thống sao lưu và khôi phục được cả cấu hình
mạng của Windows (IPv4/IPv6, tường lửa, route, hosts, SMB share, portproxy, Defender), vì đây thường là phần mất
nhiều thời gian nhất khi dựng lại một máy chủ.

## Thành phần

| Thành phần | Chạy ở đâu | Làm gì |
|---|---|---|
| `desktop/` | Máy của quản trị viên | **App quản trị Backup Console** (PySide6/Qt): giám sát, sao lưu, khôi phục, quản lý máy, cloud |
| `server/` | Máy chủ, cổng 5000 | API cho app và agent, giao việc theo từng máy, lịch, RPO, thông báo, đẩy kho lên cloud |
| `agent/` | Từng máy cần bảo vệ | Tự đăng ký, nhận việc của đúng máy mình, sao lưu file và cấu hình Windows, khôi phục |
| `kho/` | Máy chủ, cổng 8080 (chỉ nghe nội bộ) | API kho v2, chỉ cho thêm: không có lệnh xoá, không ghi đè |
| `core/` | Dùng chung | Chia mẩu, khử trùng lặp, mã hoá, cổng chặn bất thường |
| Cloud S3 | AWS S3 / Backblaze B2 / Wasabi / MinIO | Bản sao bất biến của kho (Object Lock): không ai xoá được trước hạn |

Giao diện web cũ (`http://<server>:5000`) vẫn chạy được, nhưng công cụ chính là app desktop.

## Luồng hoạt động

```
                       Tailscale / VPN (mã hoá WireGuard, không mở cổng ra Internet)
 App quản trị ──HTTPS/HTTP──► SERVER :5000 ◄──── long-poll việc + kênh điều khiển ──── agent máy 1, 2, ... N
 (Backup Console)               │   ▲                                                    │  khoá riêng từng máy
                                │   └──────── kho qua server (/api/kho) ◄────────────────┘  (dữ liệu đã mã hoá)
                                ▼
                           kho v2 :8080 ──── đẩy hằng ngày, chỉ thêm ────► S3 + Object Lock (COMPLIANCE, N ngày)
```

**1. Giao việc theo từng máy.** Mỗi agent tự đăng ký lần đầu bằng token tài khoản và nhận một **khoá riêng của máy**
(server chỉ giữ SHA-256 của khoá). Quản trị viên khoá hoặc gỡ một máy mà các máy khác không bị ảnh hưởng. Mỗi tác vụ
ghi rõ máy đích; agent giữ một kết nối long-poll nên việc xuống máy gần như tức thì. Agent không mở cổng nào: app duyệt
thư mục hay xem thông tin máy trạm qua **kênh điều khiển ngược** (server → agent), chạy được qua NAT và Tailscale.

**2. Sao lưu file.** Agent chép nguyên file và thư mục ra nơi người dùng chọn. Trước khi chép, cổng chặn so danh sách
file với lần chép thành công trước. Có dấu hiệu ransomware thì job dừng ngay và bản sao cũ giữ nguyên. Khi chép,
agent ghi vào tên tạm rồi mới đổi tên, nên lỗi giữa chừng không làm mất bản cũ. Chế độ "Lưu thành bản mới" giữ lại mọi bản
cũ, mỗi bản có ngày giờ trong tên.

**3. Sao lưu cấu hình vào kho v2.** Agent chụp cấu hình Windows bằng một tiến trình PowerShell, rồi đưa vào kho v2:

- Cắt dữ liệu thành mẩu theo nội dung (FastCDC), ID mỗi mẩu là HMAC-SHA256.
- Hỏi kho xem thiếu mẩu nào và chỉ gửi mẩu còn thiếu. Dữ liệu không đổi thì lần sau gần như không gửi gì.
- Mẩu được nén zstd, mã hoá AES-256-GCM rồi gom thành pack khoảng 16 MiB.
- Snapshot (danh sách file) ghi sau cùng. Đứt mạng giữa chừng thì lần sau chỉ gửi phần còn thiếu.
- Khoá chính nằm ở máy agent, được bọc bằng mật khẩu qua scrypt. Server và kho không giữ khoá, nên lấy được ổ kho
  cũng không đọc được nội dung hay tên file.

**4. Cổng chặn bất thường.** Hệ thống báo động khi file mồi `~bks_canary*` bị sửa hoặc xoá, hoặc khi nhiều file đổi
cùng lúc mà phần lớn trông như đã bị mã hoá (entropy cao, đuôi `.locked`, `.encrypted`...). Khi đó sao lưu dừng,
không có gì bị ghi đè, và web hiện thông báo đỏ "CỔNG CHẶN BẤT THƯỜNG".

**5. Khôi phục.** Luôn có nút Chạy thử để xem trước sẽ thêm, ghi đè, xoá bao nhiêu file. Agent chỉ ghi file thiếu hoặc
khác; file thừa (ví dụ file `.locked` do ransomware tạo) chỉ bị xoá khi người dùng tick. Với bản cấu hình, có thể tick
"Áp dụng lại cấu hình mạng và hệ thống".

**6. Kho chỉ cho thêm.** API kho trả 405 cho DELETE, PATCH, MOVE; PUT trùng ID thì bỏ qua. Pack được kiểm tra SHA-256
khi kho nhận và khi khôi phục, nên sửa 1 byte trong kho cũng bị phát hiện.

**7. Theo dõi.** Trang Tổng quan cho biết RPO, tức tuổi của bản sao lưu thành công gần nhất: xanh khi trong mục tiêu
24 giờ, vàng khi trễ hoặc lần gần nhất thất bại, đỏ khi quá hạn, tính riêng cho **từng máy**. Sự kiện quan trọng hiện
ở mục Cảnh báo, có nút xác nhận Bình thường / Sự cố, hiện thông báo ở khay hệ thống và gửi Telegram nếu đã cấu hình bot.

**8. Cloud bất biến.** Server đẩy kho lên S3 có Object Lock: chỉ đẩy file mới (kho chỉ thêm nên file cũ không đổi),
snapshot đẩy sau cùng, mỗi file kiểm MD5 khi tải lên. Chế độ COMPLIANCE khiến cả tài khoản root của cloud cũng không xoá
hay sửa được trước hạn giữ. Nút "Thử xoá bản đang khoá" chứng minh điều đó: cloud phải trả lỗi từ chối. Khi mất trắng
máy chủ, "Khôi phục từ cloud" tải kho về, kiểm SHA-256 từng pack rồi khôi phục như bình thường.

## Cài đặt

Cần Windows 10/11 hoặc Windows Server và Python 3.11.

```bat
install.bat
```

`install.bat` tạo `.venv` và cài thư viện trong `requirements.txt` (server + agent). Máy của quản trị viên cài thêm
app: `.venv\Scripts\python -m pip install -r requirements-console.txt`. Máy phát triển (test cloud giả lập, đóng gói
`.exe`): `requirements-dev.txt`. Máy không có Internet thì chạy `download_wheels.bat` ở máy có mạng rồi chép `wheels\` sang.

## Triển khai trong doanh nghiệp (nhiều máy, không dùng localhost)

1. **Mạng.** Cài [Tailscale](https://tailscale.com) trên máy chủ và mọi máy trạm, đăng nhập cùng một tailnet. Mỗi máy
   có IP `100.x.y.z` và tên MagicDNS cố định, kết nối mã hoá đầu-cuối, không cần mở cổng trên router. VPN công ty hoặc
   cùng mạng LAN cũng dùng được.
2. **Máy chủ** (PowerShell quyền Administrator, tại thư mục mã nguồn):

   ```powershell
   powershell -ExecutionPolicy Bypass -File deploy\server\cai_dat_server.ps1 -PublicUrl http://may-chu.tailnet-abc.ts.net:5000
   ```

   Server chạy nền bằng SYSTEM khi máy khởi động, tự chạy lại khi lỗi. Tường lửa chỉ mở cổng 5000 cho dải Tailscale
   `100.64.0.0/10` (thêm `-AllowLan` để mở cho mạng LAN). `-PublicUrl` là địa chỉ máy trạm dùng để tới server;
   script từ chối `localhost` / `127.0.0.1`. Kho chạy kèm theo `kho\start_kho.bat` (chỉ nghe 127.0.0.1, agent đi
   qua server). Mật khẩu admin lần đầu nằm ở `instance\admin_password.txt`.
3. **App quản trị** trên máy của quản trị viên: `desktop\start_console.bat` (hoặc `BackupConsole.exe`), nhập địa chỉ
   server, đăng nhập. Muốn dùng HTTPS với chứng chỉ riêng của công ty thì tick "CA tự ký" và chọn file CA.
4. **Thêm máy trạm.** Trong app: Máy trạm → Thêm máy. Hộp thoại gợi ý địa chỉ server (ưu tiên Tailscale, cảnh báo nếu là
   loopback) và sinh sẵn cấu hình. Trên máy trạm (Administrator):

   ```powershell
   powershell -ExecutionPolicy Bypass -File deploy\agent\cai_dat_agent.ps1 -ServerUrl http://may-chu.tailnet-abc.ts.net:5000 -Token <token>
   ```

   Agent chạy nền bằng SYSTEM khi máy khởi động (không cần ai đăng nhập), tự đăng ký và hiện trong app sau vài giây.
   File mật khẩu kho (`V2_PASSWORD_FILE`) được khoá quyền chỉ SYSTEM + Administrators đọc.
5. **Cloud.** Trong app: Cloud bất biến → nhập endpoint S3, bucket, access key → Tạo bucket (bật Object Lock) → chọn
   COMPLIANCE và số ngày giữ → bật đẩy hằng ngày → Thử xoá bản đang khoá để kiểm chứng. Demo không cần tài khoản cloud:
   chạy MinIO trên một máy trong tailnet (`minio server D:\minio-data`), endpoint `http://<IP Tailscale>:9000`, tick
   Path-style.

Đóng gói `.exe` để chép sang máy không cài Python (cần `requirements-dev.txt`): `deploy\build_desktop.ps1`, thêm
`-Agent` để đóng gói cả agent. Kết quả là `dist\BackupConsole\` (khoảng 120 MB) và `dist\BackupAgent\` (khoảng 30 MB); chép
nguyên thư mục. Kiểm tra bản đóng gói: `BackupConsole.exe --selftest kiem_tra.png --server http://<server>:5000`
(mã thoát 0 là đạt, chi tiết trong `%APPDATA%\BackupSystem\Backup Console\logs\console.log`). Trên máy trạm, agent
đóng gói đọc `agent\agent_config.txt` nằm cạnh `BackupAgent.exe`; cài dịch vụ bằng
`deploy\agent\cai_dat_agent.ps1 -Exe <thư mục>\BackupAgent.exe -RepoDir <thư mục>`.

Chạy thủ công để thử: `server\start_server.bat`, `kho\start_kho.bat`, `agent\start_agent.bat` (Administrator),
`desktop\start_console.bat`.

## Hướng dẫn demo trên một máy

### Chuẩn bị

Mở PowerShell tại thư mục mã nguồn:

```powershell
powershell -ExecutionPolicy Bypass -File deploy\demo\chuan_bi_demo.ps1 -Reset
deploy\demo\demo_1_may.bat
$PW="D:\DemoBackup\secrets\kho.txt"; $KHO="http://127.0.0.1:8080"; $env:PYTHONIOENCODING="utf-8"
```

Script tạo `D:\DemoBackup` gồm dữ liệu mẫu, kho v2 và mật khẩu kho; `-Reset` xoá bản cũ để làm lại từ đầu.
`demo_1_may.bat` mở kho, server, agent và trình duyệt. Đăng nhập `admin / demo12345`.

### Các bước

1. **Tổng quan.** RPO đang đỏ vì chưa có bản sao lưu nào, agent hiện xanh.
2. **Sao lưu file.** Vào Sao lưu, thêm thư mục `D:\DemoBackup\DuLieu`, nơi lưu `D:\DemoBackup\BanSao`, bấm Bắt đầu.
   RPO chuyển xanh.
3. **Xoá nhầm rồi khôi phục.** Xoá thư mục `tai_lieu` trong dữ liệu mẫu. Vào Bản sao lưu, chọn bản Sao chép file,
   bấm Chạy thử rồi Khôi phục.
4. **Khử trùng lặp.** Chạy lệnh dưới 2 lần, sửa một file `.txt`, chạy lần 3. Lần đầu gửi khoảng 30 MB, lần 2 gửi 0 MB,
   lần 3 chỉ gửi vài trăm KB.

   ```powershell
   .venv\Scripts\python -m core backup --repo $KHO --password-file $PW D:\DemoBackup\DuLieu
   ```

5. **Mã hoá.** Tạo một file bí mật, sao lưu, rồi tìm chuỗi bí mật trong dữ liệu gốc và trong kho:

   ```powershell
   Set-Content D:\DemoBackup\DuLieu\BI_MAT_luong_thang_12.txt "BANG LUONG - MAT KHAU WIFI: HutechDemo2026" -Encoding UTF8
   .venv\Scripts\python -m core backup --repo $KHO --password-file $PW D:\DemoBackup\DuLieu
   @(Get-ChildItem D:\DemoBackup\DuLieu -Recurse -File | Select-String -SimpleMatch "MAT KHAU WIFI" -List).Count   # 1
   @(Get-ChildItem D:\DemoBackup\kho -Recurse -File | Select-String -SimpleMatch "MAT KHAU WIFI" -List).Count      # 0
   @(Get-ChildItem D:\DemoBackup\kho -Recurse -File | Select-String -SimpleMatch "BI_MAT_luong" -List).Count       # 0
   Set-Content D:\DemoBackup\sai.txt "matkhausai123"
   .venv\Scripts\python -m core snapshots --repo $KHO --password-file D:\DemoBackup\sai.txt                        # sai mật khẩu
   .venv\Scripts\python -m core ls --repo $KHO --password-file $PW latest | Select-String BI_MAT                   # đúng mật khẩu
   ```

   Mở một file bất kỳ trong `D:\DemoBackup\kho\packs` bằng Notepad: toàn ký tự rác.
6. **Ransomware.** Giả lập mã hoá dữ liệu mẫu, sau đó bấm Sao lưu ngay trên web:

   ```powershell
   powershell -ExecutionPolicy Bypass -File deploy\demo\gia_ransomware.ps1 -Data D:\DemoBackup\DuLieu
   ```

   Job thất bại với "BẤT THƯỜNG - đã dừng, không chép gì", mục Thông báo có dòng đỏ, bản sao trong `BanSao` vẫn sạch.
   Vào Bản sao lưu, chọn bản Sao chép file, tick "Xoá file không có trong bản sao lưu", bấm Khôi phục. File `.locked`
   biến mất.
7. **Kho không cho xoá.** Các lệnh xoá và ghi đè đều bị từ chối, dữ liệu kho còn nguyên:

   ```powershell
   .venv\Scripts\python bench\dien_tap.py k5 --repo $KHO --password-file $PW
   ```

8. **Kiểm tra bản sao lưu.** Ở Cài đặt, bấm Khôi phục thử ngay (khôi phục vài file ngẫu nhiên, so SHA-256) và
   Kiểm tra toàn vẹn kho.

### Khôi phục cấu hình mạng (cần Administrator)

Đóng cửa sổ AGENT, mở cmd bằng Run as administrator rồi chạy lại agent:

```bat
cd /d <thư mục mã nguồn>
call D:\DemoBackup\demo.env.cmd
.venv\Scripts\python -m agent
```

Thư mục `test-scripts\` có từng cặp file: `doi_*.bat` đổi một thành phần sang giá trị khác (cần Administrator),
`check_*.bat` chỉ xem. Biến `ADAPTER` ở đầu các file IPv4/IPv6 phải là tên card đang dùng (xem `ipconfig`),
hiện đặt là `Wi-Fi`.

1. Chạy `check_all.bat`: tường lửa ON, file hosts gốc.
2. Trên web: Sao lưu, chọn "Chỉ cấu hình hệ thống", bấm Bắt đầu.
3. Chạy `doi_1_firewall_all.bat` và `doi_5_hosts.bat` bằng Run as administrator. Tường lửa OFF, hosts có dòng lạ.
4. Chạy `check_all.bat` để thấy cấu hình đã đổi.
5. Trên web: Bản sao lưu, chọn bản cấu hình, tick "Áp dụng lại cấu hình mạng và hệ thống", Chạy thử rồi Khôi phục.
6. Chạy `check_all.bat`: mọi thứ về như bước 1.

Trang Mạng còn cho chụp cấu hình hiện tại thành profile và áp profile sang máy khác (có chạy thử trước).

Đừng chạy `doi_all.bat` trên máy đang dùng: file này đổi IP sang tĩnh nên máy mất Internet cho tới khi khôi phục.
Nếu tường lửa chưa bật lại: `netsh advfirewall set allprofiles state on` (Administrator).

## Kiểm thử

```bat
.venv\Scripts\python -m pytest -q
.venv\Scripts\python bench\dien_tap.py k8      rem lật bit trong kho tạm, check và restore phải bắt được
```

`tests\test_nhieu_may.py` kiểm tra nhiều máy: khoá riêng, giao việc đúng máy, khôi phục sang máy khác, long-poll,
kênh điều khiển, khoá / gỡ máy, nâng cấp từ agent cũ, kho qua server. `tests\test_cloud_s3.py` chạy trên S3 giả lập
(moto, cần `requirements-dev.txt`): Object Lock, chỉ đẩy phần mới, thử xoá bị từ chối, khôi phục thảm hoạ từ cloud.

## Cấu trúc thư mục

```
desktop/       app quản trị Backup Console (PySide6): app.py khởi động, mainwindow.py, pages/ từng màn hình
server/        API (server.py), agenthub (long-poll, kênh điều khiển), cloud.py (S3 Object Lock), lịch, RPO, thông báo
agent/         vòng nhận việc, chép file, cổng chặn, cấu hình Windows, router
kho/           API kho v2 chỉ cho thêm
core/          chia mẩu, mã hoá, pack, kho, cổng chặn bất thường, CLI (python -m core)
shared/        cấu hình, CSDL SQLite, mã hoá file .bkup
deploy/        cài server / agent (SYSTEM, tường lửa), đóng gói .exe, cài kho (Caddy mTLS, NTFS chặn xoá), script demo
scripts/       sao lưu và kiểm tra SQL Server
bench/         đo đạc và diễn tập sự cố
test-scripts/  .bat đổi / kiểm tra cấu hình mạng
tests/         pytest
```
