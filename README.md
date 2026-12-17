# Giải pháp Backup toàn diện và hiệu quả cho doanh nghiệp

Đồ án chuyên ngành Mạng máy tính, Trường Đại học Công nghệ TP.HCM (HUTECH).
Phát triển tiếp từ đồ án cơ sở của Đỗ Hồng Anh Duy (MSSV 2380603083, lớp 23DTHC3, GVHD Nguyễn Văn Cẩn).

Hệ thống sao lưu kiểu server - agent cho doanh nghiệp nhỏ. Ngoài file, hệ thống sao lưu và khôi phục được cả cấu hình
mạng của Windows (IPv4/IPv6, tường lửa, route, hosts, SMB share, portproxy, Defender), vì đây thường là phần mất
nhiều thời gian nhất khi dựng lại một máy chủ.

## Thành phần

| Thành phần | Chạy ở đâu | Làm gì |
|---|---|---|
| `server/` | PC giữ dữ liệu, cổng 5000 | Web điều khiển, API cho agent, lịch sao lưu, theo dõi RPO, thông báo |
| `agent/` | Máy cần bảo vệ | Nhận việc từ server, chép file, chụp và áp lại cấu hình mạng |
| `kho/` | PC giữ dữ liệu, cổng 8080 | API kho v2, chỉ cho thêm: không có lệnh xoá, không ghi đè |
| `core/` | Dùng chung | Chia mẩu, khử trùng lặp, mã hoá, cổng chặn bất thường |

Trình duyệt chỉ cần mở `http://<IP server>:5000`. Giao diện web không cần build và không tải gì từ Internet.

## Luồng hoạt động

```
 Trình duyệt ──HTTP──► server ◄── hỏi việc vài giây/lần ── agent ──► nơi lưu bản chép file (ổ khác, ổ mạng)
                         │                                  │
                         └──── đọc thống kê ────► kho v2 ◄──┘  cấu hình hệ thống, đã mã hoá
```

**1. Giao việc.** Người dùng bấm Sao lưu trên web, server ghi một job vào CSDL. Agent hỏi server vài giây một lần,
nhận job của đúng tài khoản sở hữu token, làm xong thì báo tiến độ và kết quả lên server.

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
24 giờ, vàng khi trễ hoặc lần gần nhất thất bại, đỏ khi quá hạn. Sự kiện quan trọng hiện ở mục Thông báo, có nút xác
nhận Bình thường / Sự cố, và được gửi qua Telegram nếu đã cấu hình bot.

## Cài đặt

Cần Windows 10/11 hoặc Windows Server và Python 3.11.

```bat
install.bat
```

`install.bat` tạo `.venv` và cài thư viện trong `requirements.txt`. Máy không có Internet thì chạy
`download_wheels.bat` ở máy có mạng rồi chép thư mục `wheels\` sang.

Chạy thủ công: `server\start_server.bat`, `kho\start_kho.bat`, rồi `agent\start_agent.bat` bằng quyền Administrator
(khôi phục IP và tường lửa cần quyền này). Token cho agent lấy ở trang Cài đặt trên web.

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

## Cấu trúc thư mục

```
server/        web + API (server.py), lịch, RPO, thông báo; static/ là giao diện
agent/         vòng nhận việc, chép file, cổng chặn, cấu hình Windows, router
kho/           API kho v2 chỉ cho thêm
core/          chia mẩu, mã hoá, pack, kho, cổng chặn bất thường, CLI (python -m core)
shared/        cấu hình, CSDL SQLite, mã hoá file .bkup
deploy/        cài kho (Caddy mTLS, NTFS chặn xoá), cài agent, đẩy lên cloud, script demo
scripts/       sao lưu và kiểm tra SQL Server
bench/         đo đạc và diễn tập sự cố
test-scripts/  .bat đổi / kiểm tra cấu hình mạng
tests/         pytest
```
