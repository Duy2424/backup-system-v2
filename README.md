# Giải pháp Backup toàn diện và hiệu quả cho doanh nghiệp

Đồ án chuyên ngành Mạng máy tính, Trường Đại học Công nghệ TP.HCM (HUTECH).
Phát triển tiếp từ đồ án cơ sở của Đỗ Hồng Anh Duy (MSSV 2380603083, lớp 23DTHC3, GVHD Nguyễn Văn Cẩn).

Hệ thống sao lưu kiểu server - agent cho doanh nghiệp nhỏ. Nó sao lưu file, và cả cấu hình mạng của Windows: IPv4/IPv6,
tường lửa, route, hosts, SMB share, portproxy, Defender. Khi phải dựng lại một máy chủ, đây thường là phần mất nhiều
thời gian nhất.

## Thành phần

| Thành phần | Chạy ở đâu | Làm gì |
|---|---|---|
| `desktop/` | Máy của quản trị viên | App quản trị Backup Console (PySide6/Qt): theo dõi, sao lưu, khôi phục, quản lý máy trạm, cloud |
| `server/` | Máy chủ, cổng 5000 | API cho app và agent, giao việc theo từng máy, lịch, RPO, thông báo, đẩy kho lên cloud |
| `agent/` | Từng máy cần sao lưu | Đăng ký với server, nhận việc của máy mình, sao lưu và khôi phục file lẫn cấu hình Windows |
| `kho/` | Máy chủ, cổng 8080 (chỉ nghe nội bộ) | API kho v2. Chỉ nhận thêm dữ liệu, không có lệnh xoá hay ghi đè |
| `core/` | Dùng chung | Chia mẩu, khử trùng lặp, mã hoá, cổng chặn bất thường |
| Cloud S3 | AWS S3, Backblaze B2, Wasabi hoặc MinIO | Bản sao của kho có Object Lock, chưa hết hạn giữ thì không ai xoá được |

## Luồng hoạt động

```
                       Tailscale / VPN (mã hoá WireGuard, không mở cổng ra Internet)
 App quản trị ──HTTPS/HTTP──► SERVER :5000 ◄──── long-poll việc + kênh điều khiển ──── agent máy 1, 2, ... N
 (Backup Console)               │   ▲                                                    │  khoá riêng từng máy
                                │   └──────── kho qua server (/api/kho) ◄────────────────┘  (dữ liệu đã mã hoá)
                                ▼
                           kho v2 :8080 ──── đẩy hằng ngày, chỉ thêm ────► S3 + Object Lock (COMPLIANCE, N ngày)
```

### Đăng ký máy và giao việc

Quản trị viên tạo một mã đăng ký, có hạn dùng và chỉ dùng được cho số máy đã định. Agent đăng ký một lần bằng mã đó,
nhận về khoá riêng của máy rồi tự xoá mã khỏi file cấu hình. Server chỉ giữ SHA-256 của mã và của khoá. Máy trạm không
giữ token tài khoản, nên lộ một máy thì cũng không mở được cả tài khoản.

Khoá hay gỡ một máy không ảnh hưởng tới các máy khác. Gỡ máy là thu hồi luôn khoá của nó: máy đó không tự đăng ký lại
được, muốn thêm lại phải có mã mới.

Việc được giao cho đúng máy đã chọn. Agent luôn giữ sẵn một kết nối long-poll tới server nên nhận việc gần như tức thì,
và bản thân nó không mở cổng nào. Khi app cần duyệt thư mục hay xem thông tin một máy trạm, server gửi yêu cầu xuống
theo chính kết nối mà agent đã mở (trong mã gọi là kênh điều khiển ngược). Nhờ vậy máy trạm nằm sau NAT hay đi qua
Tailscale đều dùng được.

### Chép file ra nơi khác

Dữ liệu có thể vào kho v2 (mục sau) hoặc được chép nguyên file, nguyên thư mục ra ổ USB, NAS hay thư mục chia sẻ. Ở cách
thứ hai, trước khi chép agent so danh sách file với lần chép thành công trước. Thấy dấu hiệu ransomware thì job dừng
ngay và bản sao cũ còn nguyên. File được ghi vào tên tạm rồi mới đổi tên, lỗi giữa chừng không làm mất bản cũ. Nếu chọn
"Lưu thành bản mới" thì bản cũ nào cũng được giữ lại, mỗi bản có ngày giờ trong tên.

File hay thư mục nguồn không đọc được (đang bị khoá, ổ bị rút) thì bản cũ của nó vẫn được giữ trong bản sao mới, và kết
quả ghi rõ mục nào bị bỏ qua. Có ba trường hợp agent dừng hẳn, không đụng tới bản sao cũ: thư mục nguồn bỗng trống trơn
trong khi lần trước còn file, nơi lưu đang là bản sao của một nguồn khác, hoặc nguồn nằm ngay trong thư mục sắp bị thay
thế.

### Sao lưu vào kho v2

Cấu hình Windows được chụp bằng một tiến trình PowerShell rồi đưa vào kho cùng với dữ liệu. Agent cắt dữ liệu thành mẩu
theo nội dung (FastCDC), lấy HMAC-SHA256 làm ID của từng mẩu, hỏi kho còn thiếu mẩu nào và chỉ gửi những mẩu đó. Dữ liệu
không đổi thì lần sau gần như không phải gửi gì.

Mẩu được nén zstd, mã hoá AES-256-GCM và gom thành pack khoảng 16 MiB. Snapshot, tức danh sách file của lần sao lưu, ghi
sau cùng. Mạng đứt giữa chừng thì lần sau agent chỉ gửi nốt phần còn thiếu.

Phần được chọn có thể chứa luôn cả kho, ví dụ chọn cả ổ `D:` trong khi kho ở `D:\kho-v2`. Khi đó agent bỏ qua kho và
ghi rõ trong kết quả. File mật khẩu kho và khoá riêng của máy cũng không được đưa vào bản sao lưu.

Khoá chính nằm ở máy agent, được bọc bằng mật khẩu qua scrypt. Server và kho không có khoá này. Ai lấy được ổ đĩa của
kho cũng không đọc được nội dung hay tên file.

### Cổng chặn bất thường

Agent báo động khi file mồi `~bks_canary*` bị sửa hoặc xoá, hoặc khi nhiều file đổi cùng lúc mà phần lớn trông như đã bị
mã hoá (entropy cao, đuôi `.locked`, `.encrypted`...). Lúc đó sao lưu dừng, không có gì bị ghi đè, và tác vụ thất bại
với lý do *Phát hiện bất thường*.

### Khôi phục

Nút Chạy thử cho biết trước sẽ thêm, ghi đè, xoá bao nhiêu file và đổi mục cấu hình nào. Khi chạy thật, agent chỉ ghi
những file thiếu hoặc khác. File thừa, ví dụ file `.locked` do ransomware tạo ra, chỉ bị xoá nếu người dùng tick chọn.
Riêng kho v2 đang có trên máy thì agent luôn để nguyên, vì các bản sao lưu mới hơn chỉ nằm trong đó. Với bản có cấu hình
thì có thêm ô "Áp lại cấu hình hệ thống". Kho hỏng một phần vẫn khôi phục được mọi file còn lành: agent nêu tên các file
không lấy lại được và không bao giờ ghi ra file sai nội dung.

Rule tường lửa được tạo lại đúng phạm vi đã chụp, gồm chương trình, dịch vụ, địa chỉ, cổng, profile, loại card, ICMP và
edge traversal. Các rule cùng tên bị xoá và tạo lại theo nhóm, nhóm nào giống hệt trên máy thì để nguyên. Có những rule
mà `netsh` không tạo lại chính xác được: rule gắn với card cụ thể, ứng dụng Store, IPsec, danh sách người dùng được
phép, và rule trong bản sao lưu cũ chưa ghi phạm vi. Gặp loại này agent bỏ qua cả nhóm, không xoá gì. Nếu đang tạo lại
mà lỗi, nó trả lại các rule cũ.

Route, SMB share và portproxy được đưa về đúng như trong bản sao lưu, thiếu thì thêm, thừa thì gỡ. Gỡ share chỉ là bỏ
chia sẻ, thư mục vẫn còn đó. Riêng route mặc định `0.0.0.0` không bị gỡ vì nó thuộc cấu hình IPv4 của card.

Card mạng chỉ được đặt lại phần đặt tay: địa chỉ, gateway, DNS. Phần do DHCP hay router cấp thì không so, vì mỗi lần cấp
một khác. Card giống bản sao lưu thì agent không chạy lệnh nào lên nó. Áp xong, agent đọc lại máy và so thêm một lần,
mục nào Windows không cho đổi thì ghi rõ trong kết quả tác vụ. Agent không có quyền quản trị thì tác vụ báo thất bại.

### Xem và tải từng file trong bản kho v2

Kho và cloud mã hoá cả tên lẫn nội dung file, server lại không có mật khẩu kho. Vì vậy khi người dùng mở một bản sao lưu
ra xem, app nhờ một agent đang trực tuyến và có mật khẩu kho đọc hộ danh sách. Agent mở snapshot, trả về tên, dung lượng
và ngày sửa, không đọc mẩu dữ liệu nào.

Người dùng duyệt thư mục hoặc tìm theo tên, đánh dấu những mục cần lấy rồi chọn máy nhận và thư mục đích. Agent ở máy
nhận tải đúng các mẩu của những mục đó, giải mã tại chỗ và ghi ra thư mục đích. Cấu trúc thư mục được giữ, tính từ thư
mục chung của các mục đã chọn. Nội dung không được giải mã ở bất cứ chỗ nào khác, kể cả server và cloud. Tên file có đi
qua server lúc xem nhưng server không lưu lại. Mỗi lần tải đều ghi nhật ký: ai tải mục nào, về máy nào, vào thư mục nào.

Tính năng này có vài giới hạn:

- Phải có ít nhất một agent có mật khẩu kho đang trực tuyến thì mới xem được danh sách. Máy nhận cũng phải là agent có
  mật khẩu kho, giống như khi khôi phục v2.
- File trùng tên ở thư mục đích bị ghi đè.
- Không dùng được với bản `.bkup` cũ và bản sao chép file. Bản sao chép vốn là file thường, không mã hoá.

### Hộp chọn thư mục trên máy trạm

Nút "Chọn…" mở một hộp trông và dùng như cửa sổ Open của Windows:

- Nút lùi, tiến, lên (Alt+←, Alt+→, Alt+↑). Khi lên thư mục cha, thư mục vừa rời được chọn sẵn.
- Thanh địa chỉ bấm được từng cấp. Bấm vào chỗ trống hoặc Ctrl+L để gõ đường dẫn.
- Ô tìm trong thư mục đang xem, không cần gõ dấu: "hop dong" khớp "Hợp đồng".
- Khung trái có lối tắt (Desktop, Documents...) và các ổ đĩa. Danh sách xem được dạng biểu tượng lớn hoặc chi tiết; ở
  dạng chi tiết, bấm tiêu đề cột ngày sửa, loại, kích thước để sắp xếp.
- Nếu đường dẫn điền sẵn là một file hoặc chưa tồn tại, hộp mở thư mục cha gần nhất và giữ nguyên chữ đã gõ.

Không dùng hộp Open thật của Windows được, vì nó chỉ thấy ổ đĩa của máy đang mở app còn thư mục cần chọn lại nằm trên
máy trạm. Muốn xem ổ của máy khác bằng Explorer thì phải chia sẻ ổ đó (SMB, cổng 445) kèm tài khoản admin, trong khi máy
trạm ở đây không mở cổng nào. Hộp này lấy danh sách từ agent qua kênh điều khiển, tối đa 200 file mỗi thư mục. Mục vừa
ẩn vừa hệ thống (`$RECYCLE.BIN`, `System Volume Information`) thì giấu đi, như Explorer.

### Kho chỉ cho thêm

API kho trả 405 cho DELETE, PATCH, MOVE. PUT trùng ID thì bỏ qua. SHA-256 của pack được kiểm tra lúc kho nhận và lúc
khôi phục, nên sửa một byte trong kho cũng bị phát hiện.

Nếu ổ đĩa của kho làm hỏng một pack, chạy `python -m core check` để biết tên pack, xoá đúng file đó trong `packs\`, khởi
động lại kho rồi sao lưu lại. Agent tự thấy kho thiếu mẩu và gửi lại, miễn là dữ liệu gốc còn trên máy.

### Theo dõi

Trang Tổng quan hiện RPO, tức tuổi của bản sao lưu thành công gần nhất, tính riêng cho từng máy. Xanh là còn trong mục
tiêu, mặc định 24 giờ. Vàng là đã trễ, hoặc lần gần nhất thất bại. Đỏ là đã quá hai lần mục tiêu, hoặc chưa có bản nào.

Sự kiện quan trọng nằm ở mục Cảnh báo, chờ xác nhận Bình thường hoặc Sự cố. App báo thêm ở khay hệ thống, và server gửi
Telegram nếu đã cấu hình bot.

### Cloud bất biến

Server đẩy kho lên S3 có Object Lock. File cũ trong kho không bao giờ đổi nên mỗi lần chỉ phải đẩy file mới, snapshot đi
sau cùng, và file nào cũng được kiểm MD5 khi tải lên. Ở chế độ COMPLIANCE, tài khoản root của cloud cũng không xoá hay
sửa được trước hạn giữ. Muốn thử thì bấm "Thử xoá bản đang khoá": cloud phải trả lỗi từ chối.

Mất trắng máy chủ thì dùng "Dựng lại kho từ cloud". Server tải kho về, kiểm SHA-256 từng pack, sau đó khôi phục như bình
thường.

## Cài đặt

Cần Windows 10/11 hoặc Windows Server, và Python 3.11.

```bat
install.bat            rem máy chủ / máy trạm (server + agent)
install.bat console    rem máy quản trị: thêm app desktop
install.bat dev        rem máy phát triển: thêm PyInstaller để đóng gói .exe
```

`install.bat` tạo `.venv` và cài thư viện theo vai trò (`requirements.txt`, `requirements-console.txt`,
`requirements-dev.txt`). Máy không có Internet thì chạy `download_wheels.bat <vai trò>` ở một máy có mạng rồi chép thư
mục `wheels\` sang. Khi gọi hai file này từ script khác, đặt `NO_PAUSE=1` để chúng không dừng chờ bấm phím.

## Triển khai trong doanh nghiệp

Phần này dành cho nhiều máy thật, không dùng localhost.

1. Cài [Tailscale](https://tailscale.com) trên máy chủ và mọi máy trạm, đăng nhập cùng một tailnet. Mỗi máy sẽ có IP
   `100.x.y.z` và tên MagicDNS cố định, kết nối giữa các máy được mã hoá đầu-cuối, không phải mở cổng trên router. Dùng
   VPN của công ty hoặc cùng mạng LAN cũng được.

2. Trên máy chủ, mở PowerShell quyền Administrator tại thư mục mã nguồn rồi chạy:

   ```powershell
   powershell -ExecutionPolicy Bypass -File deploy\server\cai_dat_server.ps1 -PublicUrl http://may-chu.tailnet-abc.ts.net:5000
   ```

   `-PublicUrl` là địa chỉ máy trạm dùng để tới server; script từ chối `localhost` và `127.0.0.1`. Server chạy nền bằng
   SYSTEM khi máy khởi động và tự chạy lại khi lỗi. Tường lửa chỉ mở cổng 5000 cho dải Tailscale `100.64.0.0/10`, thêm
   `-AllowLan` nếu muốn mở cho cả mạng LAN. Mật khẩu admin lần đầu nằm ở `instance\admin_password.txt`.

   Kho chạy riêng bằng `kho\start_kho.bat`. Nó chỉ nghe 127.0.0.1, agent gửi dữ liệu tới kho qua server.

   Trước khi đăng ký task, script khoá quyền thư mục cài đặt (`deploy\common\khoa_thu_muc.ps1`). Task chạy bằng SYSTEM
   và nạp mã Python từ thư mục này, nên nếu người dùng thường ghi được vào đó thì họ có đường leo lên quyền SYSTEM. Khoá
   xong, chủ sở hữu là Administrators, chỉ SYSTEM và Administrators sửa được. Người dùng thường đọc được mã nguồn và
   `.venv`, còn CSDL, `instance\`, `storage\`, `work\` thì chỉ admin vào được. Script dừng lại nếu trong thư mục có
   junction hay symlink, hoặc nếu người dùng thường sửa được Python gốc mà `.venv` dùng.

   Nên để mã nguồn ở một thư mục riêng như `C:\BackupSystem`, không để trong thư mục cá nhân hay OneDrive, và tạo
   `.venv` bằng bản Python cài cho mọi người dùng (`C:\Program Files`). Sau khi khoá, muốn cập nhật mã (`git pull`) phải
   mở PowerShell quyền Administrator.

3. Trên máy của quản trị viên, chạy `desktop\start_console.bat` (hoặc `BackupConsole.exe`), nhập địa chỉ server và đăng
   nhập. Nếu server dùng HTTPS với chứng chỉ riêng của công ty thì tick "CA tự ký" và chọn file CA.

4. Để thêm máy trạm, vào Máy trạm > Thêm máy trong app, chọn hạn dùng và số máy rồi bấm "Tạo mã đăng ký". Hộp thoại gợi
   ý sẵn địa chỉ server (ưu tiên Tailscale, cảnh báo nếu là loopback), cấu hình và lệnh cài. Mã có dạng `dk_…`, chỉ hiện
   một lần. Danh sách mã đã tạo cho biết mã nào còn dùng được và có nút thu hồi.

   Chép thư mục chương trình sang máy trạm, nhớ kèm `deploy\` (script cần `deploy\common\`), rồi chạy bằng quyền
   Administrator:

   ```powershell
   powershell -ExecutionPolicy Bypass -File deploy\agent\cai_dat_agent.ps1 -ServerUrl http://may-chu.tailnet-abc.ts.net:5000 -Token dk_...
   ```

   Agent chạy nền bằng SYSTEM khi máy khởi động, không cần ai đăng nhập. Nó đăng ký bằng mã, xoá mã khỏi
   `agent\agent_config.txt` rồi hiện trong app sau vài giây. Mã hết hạn, hết lượt hoặc bị thu hồi thì bị từ chối. Khi đó
   dán mã mới vào `agent_config.txt` là được, agent đọc lại file này mỗi phút nên không cần khởi động lại.

   Script cũng khoá quyền thư mục agent như trên máy chủ. `agent_config.txt` và file mật khẩu kho (`V2_PASSWORD_FILE`)
   chỉ SYSTEM và Administrators đọc được.

5. Nếu nâng cấp từ bản dùng token tài khoản: agent không còn nhận loại token này, cả lúc đăng ký lẫn lúc gọi API. Máy đã
   có khoá riêng (`instance\agent_identity.json`) chạy tiếp bình thường, máy chưa có thì cần mã đăng ký. Token còn sót
   trong `agent_config.txt` sẽ được agent xoá đi. Token tài khoản giờ chỉ dùng cho webhook `/api/notify` (Cài đặt >
   Token webhook), và vì token cũ từng nằm trên mọi máy trạm nên hãy tạo token mới. Chạy lại `cai_dat_server.ps1`,
   `cai_dat_agent.ps1` và `cai_dat_kho.ps1` trên các máy đã cài để khoá quyền thư mục.

6. Muốn có bản sao trên cloud, vào Cloud bất biến, nhập endpoint S3, bucket và access key rồi bấm "Tạo bucket (bật
   Object Lock)". Chọn COMPLIANCE và số ngày giữ, bật đẩy hằng ngày, sau đó bấm "Thử xoá bản đang khoá" để kiểm chứng.
   Demo thì không cần tài khoản cloud: chạy MinIO trên một máy trong tailnet (`minio server D:\minio-data`), endpoint là
   `http://<IP Tailscale>:9000` và tick Path-style.

### Đóng gói .exe

Máy không cài Python thì dùng bản `.exe`. Sau `install.bat dev`, chạy
`powershell -ExecutionPolicy Bypass -File deploy\build_desktop.ps1`, thêm `-Agent` để đóng gói cả agent. Kết quả nằm ở
`dist\BackupConsole\` (khoảng 120 MB) và `dist\BackupAgent\` (khoảng 30 MB), khi chép sang máy khác phải chép nguyên thư
mục.

Kiểm tra bản đóng gói bằng `BackupConsole.exe --selftest kiem_tra.png --server http://<server>:5000`. Mã thoát 0 là đạt,
chi tiết ghi trong `%APPDATA%\BackupSystem\Backup Console\logs\console.log`.

Agent đóng gói đọc `agent\agent_config.txt` nằm cạnh `BackupAgent.exe`. Cài nó thành dịch vụ bằng
`deploy\agent\cai_dat_agent.ps1 -Exe <thư mục>\BackupAgent.exe -RepoDir <thư mục>`.

### Chạy thủ công và phím tắt

Để chạy thử mà không cài dịch vụ: `server\start_server.bat`, `kho\start_kho.bat`, `agent\start_agent.bat`
(Administrator), `desktop\start_console.bat`.

Trong app, `Ctrl+1` tới `Ctrl+9` chuyển màn hình theo thứ tự thanh bên, `Ctrl+N` mở Sao lưu ngay, `Ctrl+F` tới ô tìm của
màn hình đang mở, `F5` làm mới. Từ một tác vụ sao lưu đã xong, bấm "Xem bản sao lưu" để mở đúng bản đó. Bấm một sự kiện
ở Tổng quan thì app mở đúng sự kiện đó, kể cả khi bộ lọc đang giấu nó.

## Sức chứa và kết quả đo áp lực

Server chạy một tiến trình (waitress, SQLite WAL). Lúc rảnh, agent chỉ giữ một kết nối tới server, là long-poll vừa nhận
việc vừa làm kênh điều khiển. Agent bản cũ giữ hai kết nối.

| | Windows | Linux |
|---|---|---|
| Kết nối TCP tối đa (`BACKUP_CONNECTION_LIMIT`) | 480, vì `select()` của Python chỉ nhận 512 socket | 2000, dùng `poll()` |
| Long-poll giữ cùng lúc | 240 (nửa số kết nối) | 448 |
| Luồng xử lý (`BACKUP_THREADS`) | 512 | 512 |

Vượt ngưỡng long-poll thì server trả ngay `503` kèm `Retry-After`, có việc hay lệnh điều khiển đang chờ thì vẫn giao
luôn. Máy bị trả 503 chuyển sang hỏi ngắn 2 đến 6 giây một lần, nên nhận việc chậm hơn vài giây chứ không bị bỏ. Báo cáo
quan trọng như sao lưu xong hay trạng thái cuối được agent gửi lại khi server quá tải hoặc mất kết nối, server nhận
trùng thì bỏ qua.

Server đo độ đông theo cả số long-poll lẫn tổng số kết nối đang mở. Khi đông, agent đang chạy việc báo tiến độ thưa hơn,
hỏi kênh điều khiển 5 giây một lần thay vì giữ long-poll, và gửi kèm `Connection: close` để server đóng kết nối ngay sau
khi trả lời. Để agent tự đóng thì không ổn: server chỉ dọn socket khi luồng I/O của nó rảnh. Lúc đo 200 máy, có tới
khoảng 260 kết nối agent đã đóng mà vẫn chiếm chỗ ở server, đủ để chạm trần 480.

Các lệnh ghi SQLite xếp hàng trên một khoá trong tiến trình, người trước commit xong là người sau chạy ngay. Nếu để
SQLite tự chờ, luồng bị chặn sẽ ngủ từng nhịp 1 đến 100 ms dù khoá đã nhả. Trên máy đo, cách xếp hàng này cho số lệnh
ghi mỗi giây cao gấp 3 đến 9 lần.

Bảng dưới là kết quả trên một máy Windows 11. Server, 200 đến 300 máy trạm giả lập và app giả lập chạy chung máy đó. Bài
đo tạo dồn 2.000 tác vụ sao lưu trong 55 đến 75 giây, trong lúc đó 5 app quản trị làm mới liên tục và lệnh điều khiển
được gửi dồn dập. Cột "Giao việc" tính từ lúc app gửi lệnh tạo tới lúc máy trạm nhận việc, cột "Lỗi trong log server"
gồm traceback và `database is locked`.

| Số máy | Tác vụ xong | Trùng / nhầm máy / mất | Xong hết sau | Giao việc p50 / p99 | Báo cáo phải gửi lại | Lỗi trong log server | Chạm trần kết nối | RAM server |
|---|---|---|---|---|---|---|---|---|
| 200 | 2.000 / 2.000 | 0 / 0 / 0 | 55 giây (37 tác vụ/giây) | 42 ms / 0,18 giây | 0 | 0 | không | 281 MB |
| 300 | 2.000 / 2.000 | 0 / 0 / 0 | 76 giây (26 tác vụ/giây) | 33 ms / 5,0 giây | 37 | 0 | có, lúc cao điểm | 271 MB |

Ở 200 máy, server giao việc kịp tốc độ app tạo việc. Lên 300 máy thì server Windows đã bão hoà: tiến trình dùng hết một
nhân CPU (giới hạn GIL của Python), luồng I/O dọn socket chậm nên lúc cao điểm vẫn chạm trần 480 kết nối. Có 37 báo cáo
"sao lưu xong" bị từ chối kết nối, agent gửi lại được hết. Không việc nào mất hay trùng.

Khuyến nghị tối đa khoảng 250 máy cho một server Windows. Nhiều hơn thì chạy server trên Linux, hoặc mỗi chi nhánh một
server.

Để so sánh, đây là các lần đo trước đó:

| Lần đo | Kết quả |
|---|---|
| Trước đợt tối ưu chịu tải | 30 máy chỉ đạt 5 tác vụ/giây, có lỗi `database is locked`, mất một tác vụ. 200 máy thì server hết 100 kết nối và máy trạm bị từ chối kết nối khoảng 7 phút |
| Trước khoá ghi SQLite và `Connection: close` | 200 máy xong sau 101 giây (20 tác vụ/giây), giao việc p99 43 giây, chạm trần kết nối; 300 máy 11 tác vụ/giây |

App quản trị được đo với 300 máy và 5.000 bản sao lưu. Server và một tiến trình cứ 2 giây ghi 3 bản sao lưu mới chạy
riêng, như khi triển khai thật. "Đứng hình" là khoảng lâu nhất giao diện không phản hồi.

| Thao tác | Đứng hình lâu nhất | Trước khi tối ưu |
|---|---|---|
| Mở trang Tổng quan / Máy trạm / Bản sao lưu / Tác vụ / Sự kiện | 17 / 65 / 100 / 73 / 37 ms | Máy trạm 528 ms |
| Bản sao lưu tự làm mới khi có bản mới (500 dòng) | 52 ms | 724 ms |
| Tác vụ tự làm mới | 25 ms | |
| "Tải thêm" 500 bản (lên 1.000 dòng) | 52 ms | 975 ms |
| Lọc theo một máy | 25 ms | |

Bảng nhanh hơn nhờ tự vẽ nhãn trạng thái và thanh tiến độ, không tạo widget cho từng ô, và khi làm mới chỉ vẽ lại dòng
đổi. Độ rộng cột được đo một lần sau cả đợt cập nhật; trước đó bảng 500 dòng đang hiện mất khoảng 25 giây để vẽ lại. Tín
hiệu đổi dòng chọn cũng chỉ phát một lần, khi dòng chọn thật sự đổi. Trang Bản sao lưu tải 500 bản một lần, còn việc lọc
theo máy làm ở server.

## Chạy thử nhanh trên một máy

Chạy `install.bat console` trước, rồi mở PowerShell tại thư mục mã nguồn. Kho v2 và lệnh `python -m core` dùng được
ngay, không cần server:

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

Muốn chạy đủ bộ trên cùng máy thì mở bốn cửa sổ, mỗi lệnh một cửa sổ, theo thứ tự này:

```powershell
.venv\Scripts\python -m kho --kho D:\ThuBackup\kho        # API kho, 127.0.0.1:8080
server\start_server.bat                                  # server, cổng 5000 (in mật khẩu admin lần đầu)
desktop\start_console.bat                                # app quản trị: Máy trạm > Thêm máy để lấy mã đăng ký
agent\start_agent.bat                                    # agent, cửa sổ quyền Administrator
```

Trước khi chạy agent, sửa bốn dòng có sẵn trong `agent\agent_config.txt` để nó đăng ký được và sao lưu vào kho vừa tạo:

```
AGENT_TOKEN=dk_...
ENGINE=v2
V2_REPO=server
V2_PASSWORD_FILE=D:\ThuBackup\mat_khau.txt
```

`dk_...` là mã đăng ký lấy trong app. Đăng ký xong, agent xoá mã khỏi file và máy hiện trong app sau vài giây.

## Cấu trúc thư mục

```
desktop/       app quản trị Backup Console (PySide6): app.py khởi động, mainwindow.py, pages/ từng màn hình
server/        API: server.py lắp app, routes/ chứa route theo nhóm chức năng (Flask blueprint), agenthub.py lo
               long-poll và kênh điều khiển, cloud.py lo S3 Object Lock, ngoài ra có lịch, RPO, thông báo
agent/         vòng nhận việc, chép file, cổng chặn, cấu hình Windows, router
kho/           API kho v2 chỉ cho thêm
core/          chia mẩu, mã hoá, pack, kho, cổng chặn bất thường, CLI (python -m core)
shared/        cấu hình, CSDL SQLite, mã hoá file .bkup
config/        mẫu lịch giới hạn tốc độ gửi (JSON)
deploy/        cài server và agent (SYSTEM, tường lửa), cài kho (Caddy mTLS, NTFS chặn xoá), đóng gói .exe;
               common/ khoá quyền thư mục cài đặt
scripts/       sao lưu và kiểm tra SQL Server
```
