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

## Luồng hoạt động

```
                       Tailscale / VPN (mã hoá WireGuard, không mở cổng ra Internet)
 App quản trị ──HTTPS/HTTP──► SERVER :5000 ◄──── long-poll việc + kênh điều khiển ──── agent máy 1, 2, ... N
 (Backup Console)               │   ▲                                                    │  khoá riêng từng máy
                                │   └──────── kho qua server (/api/kho) ◄────────────────┘  (dữ liệu đã mã hoá)
                                ▼
                           kho v2 :8080 ──── đẩy hằng ngày, chỉ thêm ────► S3 + Object Lock (COMPLIANCE, N ngày)
```

**1. Giao việc theo từng máy.** Mỗi agent đăng ký một lần bằng **mã đăng ký** do quản trị viên tạo (có hạn, dùng cho
số máy định trước) và nhận một **khoá riêng của máy**; server chỉ giữ SHA-256 của mã và của khoá. Đăng ký xong agent
tự xoá mã khỏi cấu hình. Máy trạm không giữ token tài khoản, nên lộ một máy không mở được cả tài khoản. Quản trị viên
khoá hoặc gỡ một máy mà các máy khác không bị ảnh hưởng; gỡ máy là thu hồi khoá, máy đó không tự đăng ký lại được,
muốn thêm lại phải có mã mới. Mỗi tác vụ ghi rõ máy đích; agent giữ một kết nối long-poll nên việc xuống máy gần như tức thì. Agent không mở cổng nào: app duyệt
thư mục hay xem thông tin máy trạm qua **kênh điều khiển ngược** (server → agent), chạy được qua NAT và Tailscale.

**2. Sao lưu file.** Agent chép nguyên file và thư mục ra nơi người dùng chọn. Trước khi chép, cổng chặn so danh sách
file với lần chép thành công trước. Có dấu hiệu ransomware thì job dừng ngay và bản sao cũ giữ nguyên. Khi chép,
agent ghi vào tên tạm rồi mới đổi tên, nên lỗi giữa chừng không làm mất bản cũ. Chế độ "Lưu thành bản mới" giữ lại mọi bản
cũ, mỗi bản có ngày giờ trong tên.

File hay thư mục nguồn không đọc được (đang bị khoá, ổ bị rút) thì bản cũ của nó được giữ trong bản sao mới, và kết quả
ghi rõ mục nào bị bỏ qua. Agent dừng và không đụng tới bản sao cũ khi thư mục nguồn bỗng trống trơn trong lúc lần trước
còn file, khi nơi lưu đang là bản sao của một nguồn khác, hoặc khi nguồn nằm trong chính thư mục sẽ bị thay thế.

**3. Sao lưu cấu hình vào kho v2.** Agent chụp cấu hình Windows bằng một tiến trình PowerShell, rồi đưa vào kho v2:

- Cắt dữ liệu thành mẩu theo nội dung (FastCDC), ID mỗi mẩu là HMAC-SHA256.
- Hỏi kho xem thiếu mẩu nào và chỉ gửi mẩu còn thiếu. Dữ liệu không đổi thì lần sau gần như không gửi gì.
- Mẩu được nén zstd, mã hoá AES-256-GCM rồi gom thành pack khoảng 16 MiB.
- Snapshot (danh sách file) ghi sau cùng. Đứt mạng giữa chừng thì lần sau chỉ gửi phần còn thiếu.
- Khoá chính nằm ở máy agent, được bọc bằng mật khẩu qua scrypt. Server và kho không giữ khoá, nên lấy được ổ kho
  cũng không đọc được nội dung hay tên file.

**4. Cổng chặn bất thường.** Hệ thống báo động khi file mồi `~bks_canary*` bị sửa hoặc xoá, hoặc khi nhiều file đổi
cùng lúc mà phần lớn trông như đã bị mã hoá (entropy cao, đuôi `.locked`, `.encrypted`...). Khi đó sao lưu dừng,
không có gì bị ghi đè, và tác vụ thất bại với lý do *Phát hiện bất thường*.

**5. Khôi phục.** Luôn có nút Chạy thử để xem trước sẽ thêm, ghi đè, xoá bao nhiêu file. Agent chỉ ghi file thiếu hoặc
khác; file thừa (ví dụ file `.locked` do ransomware tạo) chỉ bị xoá khi người dùng tick. Với bản cấu hình, có thể tick
"Áp dụng lại cấu hình mạng và hệ thống". Nếu một phần kho bị hỏng, agent vẫn lấy lại mọi file còn lành và nêu tên các
file không lấy lại được; không bao giờ ghi ra file sai nội dung.

Rule tường lửa được tạo lại đúng phạm vi đã chụp: chương trình, dịch vụ, địa chỉ, cổng, profile, loại card, ICMP, edge
traversal. Các rule cùng tên được xoá và tạo lại cả nhóm; nhóm giống hệt máy hiện tại thì để nguyên. Agent bỏ qua cả nhóm,
không xoá gì, khi `netsh` không tạo lại được chính xác: rule gắn với card cụ thể, ứng dụng Store, IPsec, danh sách người
dùng được phép, hoặc bản sao lưu cũ chưa ghi phạm vi rule. Nếu tạo lại thất bại giữa chừng, agent trả lại các rule cũ.

Route, SMB share và portproxy được đưa về đúng bản sao lưu: mục thiếu được thêm, mục có trên máy mà bản sao lưu
không có thì bị gỡ. Gỡ share chỉ bỏ chia sẻ, thư mục giữ nguyên. Route mặc định `0.0.0.0` thuộc cấu hình IPv4
của card nên không bị gỡ.

**Xem file và tải từng file (bản kho v2).** Kho và cloud vẫn mã hoá cả tên lẫn nội dung, nhưng người
dùng vẫn biết trong bản có gì:

- Server không giữ mật khẩu kho, nên danh sách do một agent đang trực tuyến có mật khẩu kho đọc. Agent mở snapshot và
  chỉ trả về tên, dung lượng, ngày sửa; không đọc mẩu dữ liệu nào.
- Người dùng duyệt thư mục, tìm theo tên, đánh dấu file hoặc thư mục, rồi chọn máy nhận và thư mục đích.
- Agent máy nhận chỉ tải các mẩu (đã mã hoá) của đúng những mục đó, giải mã tại máy rồi ghi ra thư mục đích. Cấu trúc
  được giữ, tính từ thư mục chung của các mục đã chọn.
- Nội dung không bao giờ được giải mã trên server, trong kho hay trên cloud. Tên file chỉ đi qua server lúc xem để tới
  app, server không lưu lại.
- Mỗi lần tải ghi nhật ký: ai tải những mục nào, về máy nào, thư mục nào.

Giới hạn:

- Cần ít nhất một agent có mật khẩu kho đang trực tuyến để xem danh sách. Máy nhận cũng phải là agent có mật khẩu kho,
  như khi khôi phục v2 bình thường.
- File trùng tên ở thư mục đích bị ghi đè.
- Bản `.bkup` cũ và bản sao chép file không dùng tính năng này. Bản sao chép vốn là file thường, không mã hoá.

**Hộp chọn thư mục / file trên máy trạm (nút "Chọn…").** Trông và dùng như cửa sổ Open của Windows:

- Nút lùi, tiến, lên (Alt+←, Alt+→, Alt+↑). Lên thư mục cha thì thư mục vừa rời được chọn sẵn.
- Thanh địa chỉ bấm được từng cấp. Bấm vào chỗ trống (hoặc Ctrl+L) để gõ đường dẫn.
- Ô tìm trong thư mục đang xem, không cần gõ dấu ("hop dong" khớp "Hợp đồng").
- Khung trái có lối tắt (Desktop, Documents...) và các ổ đĩa. Xem dạng biểu tượng lớn hoặc chi tiết (ngày sửa, loại,
  kích thước, bấm tiêu đề cột để sắp xếp).
- Đường dẫn có sẵn là một file hoặc chưa tồn tại thì hộp mở thư mục cha gần nhất và giữ nguyên chữ đã gõ.

Đây không phải hộp Open thật của Windows. Hộp Open thật chỉ thấy ổ đĩa của máy đang mở app, còn thư mục cần chọn nằm trên
máy trạm. Muốn xem ổ máy khác bằng Explorer thì phải mở chia sẻ ổ (SMB, cổng 445) kèm tài khoản admin, trái với thiết kế
máy trạm không mở cổng nào. Ở đây agent đọc danh sách qua kênh điều khiển, ẩn mục vừa ẩn vừa hệ thống (`$RECYCLE.BIN`,
`System Volume Information`) như Explorer, và gửi tối đa 200 file mỗi thư mục.

**6. Kho chỉ cho thêm.** API kho trả 405 cho DELETE, PATCH, MOVE; PUT trùng ID thì bỏ qua. Pack được kiểm tra SHA-256
khi kho nhận và khi khôi phục, nên sửa 1 byte trong kho cũng bị phát hiện.

Khi ổ đĩa của kho làm hỏng một pack: chạy `python -m core check` để biết tên pack, xoá đúng file đó trong `packs\`, khởi
động lại kho rồi sao lưu lại. Agent tự nhận ra kho thiếu mẩu và gửi lại, với điều kiện dữ liệu gốc còn trên máy.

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
install.bat            rem máy chủ / máy trạm (server + agent)
install.bat console    rem máy quản trị: thêm app desktop
install.bat dev        rem máy phát triển: thêm moto (S3 giả lập) và PyInstaller
```

`install.bat` tạo `.venv` và cài thư viện theo vai trò (`requirements.txt`, `requirements-console.txt`,
`requirements-dev.txt`). Máy không có Internet: chạy `download_wheels.bat <vai trò>` ở máy có mạng rồi chép `wheels\`
sang. Đặt `NO_PAUSE=1` để hai file không dừng chờ phím khi gọi từ script khác.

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

   Task chạy bằng SYSTEM nạp mã Python từ thư mục cài đặt, nên thư mục mà người dùng thường ghi được là đường leo
   thang lên SYSTEM. Vì vậy trước khi đăng ký task, script **khoá quyền thư mục cài đặt**
   (`deploy\common\khoa_thu_muc.ps1`): chủ sở hữu là Administrators, chỉ SYSTEM + Administrators sửa được; người
   dùng thường chỉ đọc mã nguồn và `.venv`; CSDL, `instance\`, `storage\`, `work\` chỉ admin. Script dừng lại nếu
   trong thư mục có junction/symlink, hoặc nếu Python gốc mà `.venv` dùng bị người dùng thường sửa được. Nên đặt mã
   nguồn ở thư mục riêng (vd `C:\BackupSystem`, không trong thư mục cá nhân hay OneDrive) và tạo `.venv` bằng Python
   cài cho mọi người dùng (`C:\Program Files`). Sau khi khoá, cập nhật mã (`git pull`) phải chạy từ PowerShell quyền
   Administrator.
3. **App quản trị** trên máy của quản trị viên: `desktop\start_console.bat` (hoặc `BackupConsole.exe`), nhập địa chỉ
   server, đăng nhập. Muốn dùng HTTPS với chứng chỉ riêng của công ty thì tick "CA tự ký" và chọn file CA.
4. **Thêm máy trạm.** Trong app: Máy trạm → Thêm máy → chọn hạn dùng và số máy → **Tạo mã đăng ký**. Hộp thoại gợi ý
   địa chỉ server (ưu tiên Tailscale, cảnh báo nếu là loopback) và sinh sẵn cấu hình cùng lệnh cài. Mã (`dk_…`) chỉ hiện
   một lần; danh sách mã đã tạo cho biết mã nào còn dùng được và có nút thu hồi. Chép thư mục chương trình kèm cả
   `deploy\` (cần `deploy\common\`) sang máy trạm, rồi chạy (Administrator):

   ```powershell
   powershell -ExecutionPolicy Bypass -File deploy\agent\cai_dat_agent.ps1 -ServerUrl http://may-chu.tailnet-abc.ts.net:5000 -Token dk_...
   ```

   Agent chạy nền bằng SYSTEM khi máy khởi động (không cần ai đăng nhập), đăng ký bằng mã, tự xoá mã khỏi
   `agent\agent_config.txt` rồi hiện trong app sau vài giây. Mã hết hạn, đã dùng hết lượt hoặc bị thu hồi thì bị từ
   chối; agent đọc lại `agent_config.txt` mỗi phút nên dán mã mới vào là dùng được ngay, không cần khởi động lại.
   Script khoá quyền thư mục agent giống máy chủ; `agent_config.txt` và file mật khẩu kho (`V2_PASSWORD_FILE`) chỉ
   SYSTEM + Administrators đọc.
5. **Nâng cấp từ bản dùng token tài khoản.** Agent không còn nhận token tài khoản (cả để đăng ký lẫn để gọi API).
   Máy đã có khoá riêng (`instance\agent_identity.json`) chạy tiếp bình thường; máy chưa có khoá cần mã đăng ký mới.
   Token tài khoản còn sót trong `agent_config.txt` được agent tự xoá. Token tài khoản giờ chỉ dùng cho webhook
   `/api/notify` (app: Cài đặt → Token webhook); vì token cũ từng nằm trên mọi máy trạm, hãy bấm tạo token mới. Chạy
   lại `cai_dat_server.ps1`, `cai_dat_agent.ps1` và `cai_dat_kho.ps1` trên các máy đã cài để khoá quyền thư mục.
6. **Cloud.** Trong app: Cloud bất biến → nhập endpoint S3, bucket, access key → Tạo bucket (bật Object Lock) → chọn
   COMPLIANCE và số ngày giữ → bật đẩy hằng ngày → Thử xoá bản đang khoá để kiểm chứng. Demo không cần tài khoản cloud:
   chạy MinIO trên một máy trong tailnet (`minio server D:\minio-data`), endpoint `http://<IP Tailscale>:9000`, tick
   Path-style.

Đóng gói `.exe` để chép sang máy không cài Python (cần `install.bat dev`): `deploy\build_desktop.ps1`, thêm
`-Agent` để đóng gói cả agent. Kết quả là `dist\BackupConsole\` (khoảng 120 MB) và `dist\BackupAgent\` (khoảng 30 MB); chép
nguyên thư mục. Kiểm tra bản đóng gói: `BackupConsole.exe --selftest kiem_tra.png --server http://<server>:5000`
(mã thoát 0 là đạt, chi tiết trong `%APPDATA%\BackupSystem\Backup Console\logs\console.log`). Trên máy trạm, agent
đóng gói đọc `agent\agent_config.txt` nằm cạnh `BackupAgent.exe`; cài dịch vụ bằng
`deploy\agent\cai_dat_agent.ps1 -Exe <thư mục>\BackupAgent.exe -RepoDir <thư mục>`.

Chạy thủ công để thử: `server\start_server.bat`, `kho\start_kho.bat`, `agent\start_agent.bat` (Administrator),
`desktop\start_console.bat`. Demo từng bước trên 2 máy (kho + server) và cloud B2: [HUONG_DAN_2_MAY.md](HUONG_DAN_2_MAY.md).

Phím tắt trong app: `Ctrl+1`…`Ctrl+9` chuyển màn hình theo thứ tự thanh bên, `Ctrl+N` mở Sao lưu ngay, `Ctrl+F` tới ô
tìm của màn hình đang mở, `F5` làm mới. Bấm vào một tác vụ sao lưu đã xong → "Xem bản sao lưu" mở đúng bản đó; bấm một
sự kiện ở Tổng quan mở đúng sự kiện đó (bỏ lọc nếu đang giấu nó).

## Sức chứa và kiểm thử áp lực

Server chạy một tiến trình (waitress, SQLite WAL). Agent bản này lúc rảnh giữ đúng một kết nối tới server: một
long-poll vừa nhận việc vừa làm kênh điều khiển. Agent bản cũ giữ hai kết nối.

| | Windows | Linux |
|---|---|---|
| Kết nối TCP tối đa (`BACKUP_CONNECTION_LIMIT`) | 480, vì `select()` của Python chỉ nhận 512 socket | 2000, dùng `poll()` |
| Long-poll giữ cùng lúc | 240 (nửa số kết nối) | 448 |
| Luồng xử lý (`BACKUP_THREADS`) | 512 | 512 |

Khi vượt ngưỡng long-poll, server trả lời ngay `503` kèm `Retry-After` (vẫn giao việc hoặc lệnh điều khiển đang chờ,
nếu có). Máy đó chuyển sang hỏi ngắn 2–6 giây một lần: nhận việc chậm hơn vài giây chứ không bị bỏ. Báo cáo quan trọng
(sao lưu xong, trạng thái cuối) được agent gửi lại khi server quá tải hoặc mất kết nối; server bỏ qua lần gửi trùng.

Server tính độ đông theo cả số long-poll lẫn tổng kết nối đang mở. Khi đông, agent đang chạy việc báo tiến độ thưa hơn,
hỏi kênh điều khiển 5 giây một lần thay vì giữ long-poll, và gửi kèm `Connection: close` để server đóng kết nối ngay
sau khi trả lời. Nếu để agent tự đóng thì server chỉ dọn socket khi luồng I/O của nó rảnh; lúc đo 200 máy có tới
khoảng 260 kết nối đã đóng phía agent vẫn chiếm chỗ của server, đủ để server chạm trần 480 kết nối. Các lệnh ghi
SQLite xếp hàng trên một khoá trong tiến trình: người trước commit xong thì người sau chạy ngay. Nếu để SQLite tự chờ,
luồng bị chặn ngủ từng nhịp 1 đến 100 ms dù khoá đã nhả. Trên máy đo, cách này cho số lệnh ghi mỗi giây cao gấp 3 đến 9
lần.

Kết quả đo áp lực trên một máy Windows 11 (server, 200–300 máy trạm giả lập và app giả lập chạy chung máy): 2.000 tác vụ
sao lưu tạo dồn trong 55–75 giây, 5 app quản trị làm mới liên tục, lệnh điều khiển dồn dập. "Giao việc" tính từ lúc
app gửi lệnh tạo tới lúc máy trạm nhận việc.

| Số máy | Tác vụ xong | Trùng / nhầm máy / mất | Xong hết sau | Giao việc p50 / p99 | Báo cáo phải gửi lại | Lỗi trong log server | Chạm trần kết nối | RAM server |
|---|---|---|---|---|---|---|---|---|
| 200 | 2.000 / 2.000 | 0 / 0 / 0 | 55 giây (37 tác vụ/giây) | 42 ms / 0,18 giây | 0 | 0 | không | 281 MB |
| 300 | 2.000 / 2.000 | 0 / 0 / 0 | 76 giây (26 tác vụ/giây) | 33 ms / 5,0 giây | 37 | 0 | có, lúc cao điểm | 271 MB |

"Lỗi trong log server" gồm traceback và `database is locked`. Ở 200 máy server giao việc kịp tốc độ app tạo việc. Ở 300
máy server Windows đã bão hoà: tiến trình dùng hết một nhân CPU (giới hạn GIL của Python), luồng I/O dọn socket chậm
nên lúc cao điểm vẫn chạm trần 480 kết nối. 37 báo cáo "sao lưu xong" bị từ chối kết nối và agent gửi lại được hết;
không việc nào bị mất hay trùng.

So với trước:

| Lần đo | Kết quả |
|---|---|
| Trước đợt tối ưu chịu tải | 30 máy chỉ đạt 5 tác vụ/giây, có lỗi `database is locked`, mất một tác vụ. 200 máy thì server hết 100 kết nối và máy trạm bị từ chối kết nối khoảng 7 phút |
| Trước khoá ghi SQLite và `Connection: close` | 200 máy xong sau 101 giây (20 tác vụ/giây), giao việc p99 43 giây, chạm trần kết nối; 300 máy 11 tác vụ/giây |

Khuyến nghị: tối đa khoảng 250 máy cho một server Windows. Nhiều hơn thì chạy server trên Linux, hoặc mỗi chi nhánh một
server.

App quản trị với 300 máy và 5.000 bản sao lưu (server và một tiến trình ghi 3 bản sao lưu mới
mỗi 2 giây chạy riêng, như triển khai thật). "Đứng hình" là khoảng lâu nhất giao diện không phản hồi:

| Thao tác | Đứng hình lâu nhất | Trước khi tối ưu |
|---|---|---|
| Mở trang Tổng quan / Máy trạm / Bản sao lưu / Tác vụ / Sự kiện | 17 / 65 / 100 / 73 / 37 ms | Máy trạm 528 ms |
| Bản sao lưu tự làm mới khi có bản mới (500 dòng) | 52 ms | 724 ms |
| Tác vụ tự làm mới | 25 ms | |
| "Tải thêm" 500 bản (lên 1.000 dòng) | 52 ms | 975 ms |
| Lọc theo một máy | 25 ms | |

Bảng tự vẽ nhãn trạng thái và thanh tiến độ (không tạo widget cho từng ô), khi làm mới chỉ vẽ lại dòng đổi, đo độ rộng
cột một lần sau cả đợt cập nhật (trước đó bảng 500 dòng đang hiện mất khoảng 25 giây để vẽ lại) và chỉ báo "đổi dòng
chọn" một lần, nếu thật sự đổi. Bản sao lưu tải 500 bản một lần, có nút "Tải thêm". Lọc theo máy làm ở server.

Bộ test áp lực `tests\stress` (`.\tasks.ps1 stress`) dồn tranh chấp thật lên kho, server và agent: nhiều máy sao
lưu song song vào cùng kho, dọn kho (prune) trong lúc khôi phục, kiểm tra toàn vẹn trong lúc sao lưu đang ghi, đẩy
cloud giữa hai lần liệt kê, fuzz mọi API của server và của kho bằng dữ liệu ngẫu nhiên / sai kiểu, làm hỏng ngẫu nhiên
từng file trong kho (phải bị phát hiện, không bao giờ âm thầm khôi phục sai), bấm ngẫu nhiên mọi nút của app quản trị
trong lúc server lỗi, chậm hoặc mất câu trả lời. Mỗi lần chạy dùng seed ngẫu nhiên và in ra; chạy lại đúng lần đó bằng
`.\tasks.ps1 stress -Seed <seed>`.

## Chạy thử nhanh trên một máy

Mở PowerShell tại thư mục mã nguồn (đã chạy `install.bat dev`). Kho v2 và CLI `python -m core` chạy được ngay, không
cần server:

```powershell
$env:PYTHONIOENCODING = "utf-8"
New-Item -ItemType Directory -Force D:\ThuBackup | Out-Null
Set-Content D:\ThuBackup\mat_khau.txt "mot-mat-khau-dai-cho-kho" -Encoding UTF8
$PW = "D:\ThuBackup\mat_khau.txt"; $KHO = "D:\ThuBackup\kho"
.venv\Scripts\python -m core init --repo $KHO --password-file $PW
.venv\Scripts\python -m core backup --repo $KHO --password-file $PW C:\Users\Public\Documents
.venv\Scripts\python -m core backup --repo $KHO --password-file $PW C:\Users\Public\Documents   # lần 2 gửi 0 byte
.venv\Scripts\python -m core snapshots --repo $KHO --password-file $PW
.venv\Scripts\python -m core restore --repo $KHO --password-file $PW latest --target D:\ThuBackup\khoi_phuc
.venv\Scripts\python -m core check --repo $KHO --password-file $PW               # giải mã và kiểm từng mẩu
```

Chạy đủ bộ (kho API, server, agent, app quản trị) trên cùng máy, mỗi lệnh một cửa sổ. Windows mặc định chặn file
`.ps1`, nên ở cửa sổ mới gõ trước `Set-ExecutionPolicy -Scope Process Bypass -Force` (chỉ có tác dụng trong cửa sổ đó):

```powershell
.venv\Scripts\python -m kho --kho D:\ThuBackup\kho        # API kho, 127.0.0.1:8080
.\tasks.ps1 server                                       # server, cổng 5000 (in mật khẩu admin lần đầu)
.\tasks.ps1 console                                      # app quản trị: Máy trạm > Thêm máy để lấy mã đăng ký
.\tasks.ps1 agent                                        # agent: điền mã vào AGENT_TOKEN= trong agent\agent_config.txt
```

Các tình huống sự cố (ransomware bị cổng chặn, dựng lại trên máy mới, kho từ chối lệnh xoá, lật bit trong kho, giới
hạn tốc độ) được diễn tập tự động trong `tests\test_incident_drills.py` và `tests\test_kho_api.py`.

## Kiểm thử

```powershell
Set-ExecutionPolicy -Scope Process Bypass -Force   # cho chạy file .ps1 trong cửa sổ này
.\tasks.ps1 test                     # toàn bộ test (app desktop chạy offscreen)
.\tasks.ps1 test -K "prune or kho"   # chỉ test có tên khớp
.\tasks.ps1 stress                   # test áp lực cao (tests\stress), seed ngẫu nhiên mỗi lần
.\tasks.ps1 stress -Seed 219781614   # chạy lại đúng một lần chạy đã lỗi
.\tasks.ps1 build -Agent             # đóng gói BackupConsole.exe + BackupAgent.exe
```

Test chạy trên máy phát triển bằng các lệnh trên. GitHub Actions (`.github/workflows/ci.yml`) không chạy test, chỉ đóng gói
hai file `.exe` và đính kèm vào lần chạy khi gắn tag `v*` hoặc bấm chạy tay ở tab Actions.

`tests\test_multi_machine.py` kiểm tra nhiều máy: khoá riêng, giao việc đúng máy, khôi phục sang máy khác, long-poll,
kênh điều khiển, khoá / gỡ máy (gỡ rồi không tự đăng ký lại), token tài khoản bị từ chối, kho qua server.
`tests\test_enrollment.py` kiểm tra mã đăng ký: dùng một lần, nhiều máy đăng ký cùng lúc không vượt số lượt, hết hạn,
thu hồi, chặn dò mã, agent tự xoá mã khỏi cấu hình. `tests\test_folder_lockdown.py` kiểm tra hàm khoá quyền thư mục cài
đặt (phát hiện thư mục người dùng thường ghi được, dừng lại khi có junction, Python gốc không an toàn). `tests\test_load_handling.py` kiểm tra các cơ chế chịu
tải: vượt ngưỡng long-poll, đánh thức đúng máy, báo sao lưu xong gửi trùng, phân trang, agent gửi lại, Telegram gộp
tin. `tests\test_concurrency_regressions.py` giữ các lỗi tìm ra khi rà soát (huỷ job đúng lúc máy nhận, báo lỗi sau khi đã báo xong,
RPO báo trùng, job vừa sao lưu file vừa cấu hình). `tests\test_desktop_tables.py` kiểm tra bảng của app làm mới từng phần
luôn khớp với vẽ lại từ đầu; `tests\test_desktop_navigation.py` chạy app thật với server: từ tác vụ mở đúng bản sao lưu
của nó, từ Tổng quan mở đúng sự kiện. `tests\test_snapshot_browse_download.py` kiểm tra xem file và tải từng file trong bản kho v2:
danh mục theo thư mục, tìm theo tên, phân trang, agent giữ danh mục trong bộ nhớ đệm và dùng kho riêng. Test này cũng
kiểm tra tải nhiều mục giữ đúng cấu trúc và từ chối yêu cầu sai (đường dẫn `..`, bản `.bkup`, người dùng khác). Nó
cũng chạy hộp thoại của app desktop với agent thật. `tests\test_folder_picker.py` kiểm tra hộp chọn thư mục: agent
liệt kê kèm ngày sửa, giới hạn số file, ẩn mục hệ thống; app desktop lùi / lên chọn sẵn thư mục vừa rời, tìm không dấu,
sắp xếp thư mục trước, đường dẫn ban đầu là file hoặc chưa tồn tại. `tests\test_cloud_s3.py` chạy trên S3 giả lập
(moto, cần `requirements-dev.txt`): Object Lock, chỉ đẩy phần mới, thử xoá bị từ chối, khôi phục thảm hoạ từ cloud.
`tests\test_data_safety.py` giữ các tình huống có thể làm mất dữ liệu: nguồn không đọc được, ổ đích đầy hoặc mất điện
đúng lúc thay bản cũ, pack hỏng, tên file mà Windows tự đổi (kết thúc bằng dấu chấm, tên `nul`).
`tests\test_reliability.py` kiểm tra mạng chập chờn, tác vụ rơi giữa đường, máy mất liên lạc rồi quay lại.
`tests\test_bad_input.py` gửi dữ liệu sai vào API. `tests\test_desktop_ui.py` và `tests\test_desktop_refresh.py` kiểm tra
giao diện: cửa sổ nhỏ, tài khoản chưa có máy, mất mạng, phím Enter, chữ bị cắt.

## Cấu trúc thư mục

```
desktop/       app quản trị Backup Console (PySide6): app.py khởi động, mainwindow.py, pages/ từng màn hình
server/        API: server.py lắp app, routes/ chứa route theo nhóm chức năng (Flask blueprint); agenthub (long-poll,
               kênh điều khiển), cloud.py (S3 Object Lock), lịch, RPO, thông báo
agent/         vòng nhận việc, chép file, cổng chặn, cấu hình Windows, router
kho/           API kho v2 chỉ cho thêm
core/          chia mẩu, mã hoá, pack, kho, cổng chặn bất thường, CLI (python -m core)
shared/        cấu hình, CSDL SQLite, mã hoá file .bkup
deploy/        cài server / agent (SYSTEM, tường lửa, khoá quyền thư mục cài đặt - common/), đóng gói .exe, cài kho
               (Caddy mTLS, NTFS chặn xoá)
scripts/       sao lưu và kiểm tra SQL Server
tests/         pytest; tests/stress: test áp lực cao (chỉ chạy khi BKS_STRESS=1)
```
