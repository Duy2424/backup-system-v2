# Giải pháp Backup toàn diện và hiệu quả cho doanh nghiệp

Đồ án chuyên ngành Mạng máy tính, Trường Đại học Công nghệ TP.HCM (HUTECH).
Phát triển tiếp từ đồ án cơ sở của Đỗ Hồng Anh Duy (MSSV 2380603083, lớp 23DTHC3, GVHD Nguyễn Văn Cẩn).

Hệ thống sao lưu kiểu server - agent cho doanh nghiệp nhỏ. Ngoài file, nó sao lưu cả cấu hình mạng của Windows (card
mạng, tường lửa, route, NAT, SMB share, proxy...) và cấu hình router MikroTik. Khi phải dựng lại một máy chủ, đây thường
là phần mất nhiều thời gian nhất.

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

### Nhiều tác vụ trên một máy

Một máy chạy được nhiều tác vụ cùng lúc, mặc định tối đa 3. Lịch hẹn 9h30 tới giờ là chạy, dù lịch 9h00 chưa xong, và
đang sao lưu vẫn khôi phục được. Ô "Cách chạy tác vụ" ở trang Máy trạm đổi mức này từ 2 tới 8, hoặc chọn đơn luồng để các
tác vụ xếp hàng chạy lần lượt. Đổi xong có hiệu lực ngay, tác vụ đang chạy không bị dừng.

Hai tác vụ chỉ chờ nhau khi cùng đọc hay đổi cấu hình Windows, cùng ghi vào một thư mục, cùng làm việc với một router,
hoặc cùng tạo ảnh hệ điều hành. Lúc đó tác vụ đến sau ghi rõ nó đang chờ gì và vẫn huỷ được. Giới hạn tốc độ gửi tính
chung cho cả máy, không nhân lên theo số tác vụ.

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
sau cùng. Mạng đứt giữa chừng thì tác vụ đợi nối lại, tối đa 30 phút, rồi chạy tiếp từ chỗ dở. Quá hạn thì tác vụ thất
bại, và lần sao lưu sau chỉ gửi nốt phần còn thiếu.

Phần được chọn có thể chứa luôn cả kho, ví dụ chọn cả ổ `D:` trong khi kho ở `D:\kho-v2`. Khi đó agent bỏ qua kho và
ghi rõ trong kết quả. File mật khẩu kho và khoá riêng của máy cũng không được đưa vào bản sao lưu.

Khoá chính nằm ở máy agent, được bọc bằng mật khẩu qua scrypt. Server và kho không có khoá này. Ai lấy được ổ đĩa của
kho cũng không đọc được nội dung hay tên file. Riêng bản `.bkup` của cách cũ (`ENGINE=v1`) mã hoá bằng khoá của tài
khoản, và khoá đó do server giữ.

### Cổng chặn bất thường

Agent báo động khi file mồi `~bks_canary*` bị sửa hoặc xoá, hoặc khi nhiều file đổi cùng lúc mà phần lớn trông như đã bị
mã hoá (entropy cao, đuôi `.locked`, `.encrypted`...). Lúc đó sao lưu dừng, không có gì bị ghi đè, và tác vụ thất bại
với lý do *Phát hiện bất thường*.

### Cấu hình mạng

Có thể chọn từng thành phần hoặc bấm "Chỉ cấu hình mạng":

| Thành phần | Sao lưu những gì |
|---|---|
| IPv4, IPv6 | Phần đặt tay của từng card: địa chỉ, gateway, DNS, metric, MTU |
| Tường lửa | Trạng thái và hành vi mặc định của 3 profile, các rule đang bật kèm phạm vi của từng rule |
| Định tuyến tĩnh | Persistent route, cả loại thêm bằng `route -p` lẫn loại thêm bằng `netsh` |
| Máy làm router | IP forwarding, NAT và ánh xạ cổng, ARP tĩnh, route IPv4/IPv6 theo card |
| Thư mục chia sẻ | SMB share, quyền truy cập và các thiết lập như mã hoá, cache, giới hạn số người |
| Port proxy | Cả bốn kiểu, từ v4tov4 tới v6tov6 |
| File hosts, Wi-Fi | Nội dung file hosts, các profile Wi-Fi kèm mật khẩu |
| Proxy | Proxy WinHTTP và proxy của người đang đăng nhập, kể cả khi agent chạy bằng SYSTEM |
| Windows Defender | Bảo vệ thời gian thực, giám sát hành vi, quét file tải về |

Phần nào Windows không trả lời được thì tác vụ thất bại và nêu tên phần đó. Agent không ghi tiếp một bản rỗng, vì lúc
khôi phục bản rỗng có nghĩa là máy không có share hay route nào, và những mục đang có sẽ bị gỡ.

Cấu hình cũng lưu được thành profile có tên, ví dụ "Máy kế toán 01", để áp sang máy khác. Card cũ được ghép với card mới
theo MAC rồi tới tên, hoặc theo chỉ định của người dùng. Chạy thử profile thì app liệt kê từng bước kèm đúng lệnh sẽ
chạy.

### Router MikroTik

Agent vào router bằng SSH và lấy hai bản: `.rsc` để đọc và so với lần trước xem cấu hình đã đổi chỗ nào, `.backup` để
nạp lại nguyên trạng. Lần đầu agent ghi vân tay khoá SSH của router, lần sau khoá khác thì từ chối kết nối. Mật khẩu SSH
được mã hoá AES-256-GCM trong CSDL. Tài khoản SSH nên thuộc nhóm `full`: thiếu quyền thì router từ chối xuất cấu hình
hoặc truyền file, khi đó tác vụ báo lỗi kèm đúng câu router trả lời.

Nạp `.backup` thay toàn bộ cấu hình rồi router khởi động lại, nên dùng trên đúng router đã sao lưu và cùng phiên bản
RouterOS. Nhập `.rsc` thì chỉ thêm vào cấu hình đang chạy, gặp mục đã có sẵn là router dừng ở dòng đó, vì vậy cách này
hợp với router vừa xoá trắng. Hai file nằm trong `storage\` của server và có cả mật khẩu đặt trên router, nên thư mục
cài đặt phải được khoá quyền như ở phần Triển khai.

### Sao lưu hệ điều hành

Nút "Sao lưu hệ điều hành…" ở trang Máy trạm bảo agent gọi `wbadmin` có sẵn trong Windows. Nó tạo một ảnh hệ thống
(system image) gồm Windows, chương trình, cài đặt và các phân vùng khởi động, trong lúc đó máy vẫn dùng bình thường.
Ảnh lưu ra một ổ NTFS khác của máy đó hoặc một thư mục chia sẻ. Hộp thoại ghi sẵn ổ nào còn bao nhiêu chỗ và ảnh gần
nhất nằm ở đâu.

Trên thư mục chia sẻ, Windows ghi đè ảnh cũ của cùng máy, lần mới mà hỏng giữa chừng thì mất cả hai. Vì vậy mỗi lần
agent tạo một thư mục con riêng có ngày giờ, tác vụ hỏng hoặc bị huỷ thì chỉ dọn thư mục của lần đó. Ảnh nào không
cần nữa thì tự xoá tay.

Dựng lại máy từ ảnh làm trong Windows Recovery, mục System Image Recovery, không cần agent hay server. Hộp thoại có
sẵn từng bước. Cả ổ hệ thống trở về lúc tạo ảnh, file mới hơn thì lấy lại từ kho.

### Khôi phục

Nút Chạy thử cho biết trước sẽ thêm, ghi đè, xoá bao nhiêu file và đổi mục cấu hình nào, danh sách nằm ở ô Kết quả chi
tiết của tác vụ. Khi chạy thật, agent chỉ ghi những file thiếu hoặc khác. File thừa, ví dụ file `.locked` do ransomware
tạo ra, chỉ bị xoá nếu người dùng tick chọn. Riêng kho v2 đang có trên máy thì agent luôn để nguyên, vì các bản sao lưu
mới hơn chỉ nằm trong đó. Với bản có cấu hình thì có thêm ô "Áp lại cấu hình hệ thống". Kho hỏng một phần vẫn khôi phục
được mọi file còn lành: agent nêu tên các file không lấy lại được và không bao giờ ghi ra file sai nội dung.

Rule tường lửa được tạo lại đúng phạm vi đã chụp, gồm chương trình, dịch vụ, địa chỉ, cổng, profile, loại card, ICMP và
edge traversal. Các rule cùng tên bị xoá và tạo lại theo nhóm, nhóm nào giống hệt trên máy thì để nguyên. Có những rule
mà `netsh` không tạo lại chính xác được: rule gắn với card cụ thể, ứng dụng Store, IPsec, danh sách người dùng được
phép, và rule trong bản sao lưu cũ chưa ghi phạm vi. Gặp loại này agent bỏ qua cả nhóm, không xoá gì. Nếu đang tạo lại
mà lỗi, nó trả lại các rule cũ.

Route, SMB share và portproxy được đưa về đúng như trong bản sao lưu, thiếu thì thêm, thừa thì gỡ. Route lấy lại cả
metric, share lấy lại cả quyền truy cập và thiết lập. Gỡ share chỉ là bỏ chia sẻ, thư mục vẫn còn đó. Riêng route mặc
định `0.0.0.0` không bị gỡ vì nó thuộc cấu hình IPv4 của card.

Card mạng chỉ được đặt lại phần đặt tay. Phần do DHCP hay router cấp thì không so, vì mỗi lần cấp một khác. Card giống
bản sao lưu thì agent không chạy lệnh nào lên nó. Áp xong, agent đọc lại máy và so thêm một lần, mục nào Windows không
cho đổi thì ghi rõ trong kết quả tác vụ. Agent không có quyền quản trị thì tác vụ báo thất bại.

### Khi hai máy mất kết nối

Đổi nhầm IP, tắt nhầm card hay thêm một rule tường lửa là máy trạm không gọi được server nữa, mà khôi phục từ app lại cần
đúng kết nối đó. Vì vậy agent tự lo phần này. Lúc còn nối được, cứ 10 phút nó ghi lại cấu hình mạng của máy vào
`instance\mang_tot.json`. Mất kết nối quá 2 phút mà cấu hình đã khác bản ghi thì agent trả lại cấu hình cũ, nối lại rồi
báo lên app đã sửa những gì. Vẫn không nối được thì nó hoàn lại như trước khi thử, và thử lại sau 30 phút, 1, 2, 4, 8
giờ. Agent chạy cùng máy với server thì theo dõi đường từ server tới máy kho.

Agent chỉ sửa những thứ cắt được đường đi ra: card bị tắt, địa chỉ, gateway, DNS, route, proxy, dòng của server trong file
hosts, và chiều ra của tường lửa (đang mặc định chặn hết, hoặc có rule chặn mới trúng địa chỉ và cổng của server). Nó
không tắt tường lửa, không đụng tới chiều vào và Wi-Fi. Cấu hình không đổi, hay máy đã mang sang mạng khác, thì nó để
nguyên và chỉ ghi nhật ký.

Khi muốn đổi IP của máy thật thì đặt `AUTO_NET_RECOVERY=0` trong `agent\agent_config.txt` và chạy lại agent trước. Nếu
không, địa chỉ mới mà chưa gọi được server thì 2 phút sau agent đưa về địa chỉ cũ. Số ghi ở đây là số giây chờ, ít nhất
30.

Máy kho không có agent thì dùng `khoi_phuc_mang.bat` (quyền Administrator). Lúc hai máy đang nối được, chọn 1 để ghi nhận.
Sau này mất kết nối thì chọn 3 để trả lại, gồm cả chiều vào của tường lửa. File này chạy được trên cả máy trạm, khi không
muốn đợi agent.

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

Cài kho bằng `deploy\kho\cai_dat_kho.ps1` thì thư mục kho được khoá thêm bằng quyền NTFS: chỉ SYSTEM và Administrators
sửa, xoá được file. Tài khoản chạy dịch vụ kho chỉ thêm được file, người đăng nhập bình thường chỉ đọc được.

Đọc được file mật khẩu kho là giải mã được cả kho. Thư mục tự tạo ở `C:\` thì ai đăng nhập cũng đọc và sửa được, nên
khoá nó lại, chỉ để SYSTEM và Administrators vào:

```powershell
icacls C:\backup-secrets /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F"
```

Nếu ổ đĩa của kho làm hỏng một pack, chạy `python -m core check` để biết tên pack, xoá đúng file đó trong `packs\`, khởi
động lại kho rồi sao lưu lại. Agent tự thấy kho thiếu mẩu và gửi lại, miễn là dữ liệu gốc còn trên máy.

Vì chỉ thêm nên kho lớn dần, thỉnh thoảng phải dọn bản cũ. Làm việc này ngay trên máy giữ kho, trong cửa sổ PowerShell
quyền Administrator, sau khi dừng dịch vụ kho:

```powershell
$KHO = "D:\kho-v2"; $PW = "C:\backup-secrets\kho.txt"          # file chứa mật khẩu kho
$DICH_VU = Get-ScheduledTask -TaskPath \BackupSystem\ -TaskName BackupKho
$DICH_VU | Disable-ScheduledTask | Stop-ScheduledTask           # chỉ Stop thì 5 phút sau nó tự chạy lại
.venv\Scripts\python -m core prune --repo $KHO --password-file $PW           # liệt kê những gì sẽ xoá
.venv\Scripts\python -m core prune --repo $KHO --password-file $PW --apply   # xoá thật
$DICH_VU | Enable-ScheduledTask | Start-ScheduledTask
```

Mặc định mỗi máy giữ 24 bản theo giờ, 7 bản theo ngày, 4 bản theo tuần và 3 bản theo tháng, đổi được bằng các tham số
như `--keep-daily 30`. Bản mới nhất của máy nào cũng được giữ. App vẫn liệt kê bản đã dọn, nhưng khôi phục bản đó thì
tác vụ báo kho không còn.

### Theo dõi

Trang Tổng quan hiện RPO, tức tuổi của bản sao lưu thành công gần nhất, tính riêng cho từng máy. Xanh là còn trong mục
tiêu, mặc định 24 giờ. Vàng là đã trễ, hoặc lần gần nhất thất bại. Đỏ là đã quá hai lần mục tiêu, hoặc chưa có bản nào.
Máy nào vừa quá hai lần mục tiêu thì có cảnh báo nêu tên máy đó, kể cả khi đang có máy khác đỏ từ trước.

Sự kiện quan trọng nằm ở mục Cảnh báo, chờ xác nhận Bình thường hoặc Sự cố. App báo thêm ở khay hệ thống, và server gửi
Telegram nếu đã cấu hình bot.

Nhật ký `work\logs\server.log` ghi ai đăng nhập, lần nào gõ sai mật khẩu, ai đổi gì và từ máy nào. Ví dụ dòng
`Thao tác: admin từ 10.1.0.5, DELETE /api/ui/schedules/7, trả 200` là admin vừa xoá lịch số 7. Server giữ khoảng 30 MB
nhật ký gần nhất.

### Cloud bất biến

Server đẩy kho lên S3 có Object Lock. File cũ trong kho không bao giờ đổi nên mỗi lần chỉ phải đẩy file mới, snapshot đi
sau cùng, và file nào cũng được kiểm MD5 khi tải lên. Ở chế độ COMPLIANCE, tài khoản root của cloud cũng không xoá hay
sửa được trước hạn giữ. Muốn thử thì bấm "Thử xoá bản đang khoá": cloud phải trả lỗi từ chối.

Hạn khoá tính từ lúc đẩy lên, trong khi bản sao lưu mới vẫn dùng lại các pack cũ. Vì vậy khi đẩy, server gia hạn cho
những file kho còn giữ mà khoá còn dưới nửa hạn. Ngừng đẩy lâu hơn số ngày giữ thì khoá sẽ hết. Access key cần quyền
liệt kê, đọc, ghi file và đọc, ghi hạn khoá (AWS gọi là `s3:GetObjectRetention` và `s3:PutObjectRetention`), không cần
quyền xoá.

File dữ liệu trên bucket mang tên là mã băm, nhìn vào không biết của ngày nào. Vì vậy mỗi bản sao lưu có thêm một file nhỏ
xếp theo năm, tháng, ngày, ví dụ `theo-ngay/2026/12/23/10-30-05_PC-KETOAN_1a2b3c4d5e6f.json`. File này ghi ngày giờ, tên
máy và mã của bản đó, cũng bị khoá như dữ liệu. Ai xem được bucket thì đọc được ngày giờ và tên máy, còn tên file và nội
dung vẫn mã hoá. Trang Cloud bất biến đọc các file này để liệt kê bản sao lưu theo tháng, ngày, giờ.

Bản đẩy lên sau không thay bản trước. Đã đẩy bản ngày 23 rồi bản ngày 24, sau mới thấy bản 23 đúng hơn, thì chọn bản 23
và bấm "Lấy bản này về…". Agent tải đúng những mẩu bản 23 cần, thẳng từ cloud, giải mã tại máy rồi ghi về chỗ cũ hoặc ra
thư mục khác. Bản 24 vẫn nằm trên cloud. Chỉ cần vài file thì bấm "Xem file và tải từng file…". Cả hai cách đều không cần
kho trên máy chủ, nên hỏng kho vẫn lấy được. Phải đăng nhập bằng tài khoản quản trị, và máy nhận phải là agent đang trực
tuyến có mật khẩu kho. Lần đầu server phải đọc phần mục lục ở cuối mỗi pack nên bucket lớn sẽ lâu hơn các lần sau.

Mất trắng máy chủ thì dùng "Dựng lại kho từ cloud". Server tải cả kho về, kiểm SHA-256 từng pack, sau đó khôi phục như
bình thường.

## Cài đặt

Cần Windows 10/11 hoặc Windows Server, và [Python 3.11](https://www.python.org/downloads/release/python-3119/) bản
64-bit. Python 3.12 cũng cài được, từ 3.13 trở lên thì chưa vì thư viện `fastcdc` không có gói dựng sẵn.

```bat
install.bat            rem máy chủ / máy trạm (server + agent)
install.bat console    rem máy quản trị: thêm app desktop
install.bat dev        rem máy phát triển: thêm PyInstaller để đóng gói .exe
```

`install.bat` tạo `.venv` và cài thư viện theo vai trò (`requirements.txt`, `requirements-console.txt`,
`requirements-dev.txt`). Máy không có Internet thì chạy `download_wheels.bat <vai trò>` ở một máy có mạng rồi chép thư
mục `wheels\` sang, trường hợp này phải dùng đúng Python 3.11. Khi gọi hai file này từ script khác, đặt `NO_PAUSE=1` để
chúng không dừng chờ bấm phím.

Lần đầu chạy, server tạo sẵn tài khoản `admin` với mật khẩu mặc định `anhduy7755`. Ai đọc trang này cũng biết mật khẩu
đó, nên dùng thật thì đổi ngay ở Cài đặt > Tài khoản, hoặc đặt biến môi trường `BACKUP_ADMIN_PASSWORD` trước lần chạy
đầu tiên. Máy đã có dữ liệu thì vẫn giữ mật khẩu đang dùng.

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
   SYSTEM khi máy khởi động. Nếu nó dừng vì lỗi thì chậm nhất 5 phút sau Task Scheduler chạy lại, lý do nằm trong
   `work\logs\server.log`. Đã cài như vậy thì không cần bấm `start_server.bat` nữa, bản chạy thêm sẽ tự thoát. Agent
   cũng thế.

   Tường lửa chỉ mở cổng 5000 cho dải Tailscale `100.64.0.0/10`. Thêm `-AllowLan` để mở cho mạng LAN cùng dải, hoặc tự
   kê các dải được vào nếu công ty chia nhiều VLAN, ví dụ `-AllowFrom 10.1.0.0/16,10.2.0.0/16`. Cài xong script gọi thử
   server rồi mới báo đang chạy. Đăng nhập lần đầu bằng mật khẩu mặc định ở mục Cài đặt, xong thì đổi ngay.

   Kho chạy riêng bằng `kho\start_kho.bat`. Nó chỉ nghe 127.0.0.1, agent gửi dữ liệu tới kho qua server.

   Trước khi đăng ký task, script khoá quyền thư mục cài đặt (`deploy\common\khoa_thu_muc.ps1`). Task chạy bằng SYSTEM
   và nạp mã Python từ thư mục này, nên nếu người dùng thường ghi được vào đó thì họ có đường leo lên quyền SYSTEM. Khoá
   xong, chủ sở hữu là Administrators, chỉ SYSTEM và Administrators sửa được. Người dùng thường đọc được mã nguồn và
   `.venv`, còn CSDL, `instance\`, `storage\`, `work\` thì chỉ admin vào được. Script dừng lại nếu trong thư mục có
   junction hay symlink, hoặc nếu người dùng thường sửa được Python gốc mà `.venv` dùng.

   Nên để mã nguồn ở một thư mục riêng như `C:\BackupSystem`, không để trong thư mục cá nhân hay OneDrive, và tạo
   `.venv` bằng bản Python cài cho mọi người dùng (`C:\Program Files`).

   Muốn cập nhật thì mở PowerShell quyền Administrator, tắt hẳn các tác vụ trước (chỉ dừng thì 5 phút sau chúng lại
   chạy), lấy mã mới rồi chạy lại `install.bat`, vì phiên bản thư viện có thể đã đổi:

   ```powershell
   Get-ScheduledTask -TaskPath \BackupSystem\ | Disable-ScheduledTask | Stop-ScheduledTask
   git pull
   .\install.bat
   ```

   Cài xong thì bật lại:

   ```powershell
   Get-ScheduledTask -TaskPath \BackupSystem\ | Enable-ScheduledTask | Start-ScheduledTask
   ```

   Bản mới có đổi file trong `deploy\` thì chạy lại script cài với đúng tham số cũ thay cho lệnh bật lại, để tác vụ và
   quyền thư mục được cập nhật theo. Máy trạm không có Git thì chép đè mã mới thay cho `git pull`, giữ lại
   `agent\agent_config.txt` và `instance\`.

   Có thể cập nhật server trước rồi tới từng máy trạm, vì agent cũ vẫn làm việc với server mới. Cột Phiên bản ở trang
   Máy trạm cho biết máy nào chưa cập nhật. Agent trước bản 1.7 vẫn chạy lần lượt từng tác vụ, không tự trả lại cấu hình
   mạng, và khi được yêu cầu lấy một bản từ cloud thì đọc bản đó từ kho.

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

## Những gì chưa có

Nên biết trước khi dùng thật:

- Quyền NTFS của file và thư mục không được sao lưu. File đang bị chương trình khác khoá thì bị bỏ qua và ghi tên trong
  kết quả, vì agent chưa dùng bản chụp ổ đĩa (VSS).
- SQL Server và Registry chỉ nằm trong bản `.bkup` khi chọn Toàn bộ. Agent tự tìm các SQL Server đang chạy trên máy,
  muốn chỉ định một cái thì đặt biến môi trường hệ thống `BACKUP_SQL_INSTANCE`. Bản cài sẵn chạy bằng SYSTEM nên mỗi
  CSDL phải được cấp quyền một lần bằng `scripts\sql\grant_system.sql`, còn khôi phục đè lên CSDL đang có thì SYSTEM cần
  thêm vai trò `dbcreator`. CSDL nào không sao lưu được thì kết quả ghi tên và lý do. Registry chỉ nhập lại trên đúng
  Windows đã tạo bản sao lưu.
- Dùng kho v2 thì lên lịch sao lưu SQL Server bằng `scripts\sql\register_tasks.ps1` rồi cho agent sao lưu thư mục chứa
  các file `.bak`. Script không xoá bản cũ nên thỉnh thoảng phải tự dọn thư mục đó.
- CSDL của server không tự sao lưu. Nên định kỳ dừng server rồi chép các file `backup_system.db*` cùng `instance\` và
  `storage\`. Mất CSDL thì dữ liệu trong kho v2 vẫn lấy lại được bằng `python -m core restore` và mật khẩu kho.
- Server chỉ nói HTTP. Đi qua Tailscale hay VPN thì đường truyền đã được mã hoá, còn dùng thẳng trên LAN thì nên đặt sau
  một reverse proxy có HTTPS như Caddy. Khi đó đặt biến môi trường hệ thống `BACKUP_TRUSTED_PROXY` bằng địa chỉ của
  proxy, cùng máy thì là `127.0.0.1`, để server thấy đúng IP từng máy. Không đặt thì một máy gõ sai mật khẩu vài lần là
  tất cả bị khoá đăng nhập. nginx phải tự thêm các header `X-Forwarded-*` và nới `client_max_body_size`, vì mặc định nó
  chỉ cho gửi 1 MB. Chứng chỉ do CA riêng của công ty cấp thì chép file CA sang từng máy trạm rồi khai ở `SERVER_CA`
  trong `agent\agent_config.txt`.
- Chỉ có một server, chưa có máy dự phòng tự thay. Server dừng thì lịch tự động cũng dừng.
- Mất kết nối giữa chừng thì chỉ tác vụ dùng kho v2 mới đợi rồi chạy tiếp. Chép file ra thư mục chia sẻ và bản `.bkup`
  thì báo lỗi, phải chạy lại.
- Khi mất kết nối, agent không tự sửa Wi-Fi và chiều vào của tường lửa. `khoi_phuc_mang.bat` cần `.venv`, nên không dùng
  được với agent đóng gói `.exe`.
- Ảnh hệ điều hành do Windows tạo nên không mã hoá, không vào kho v2, không lên cloud và chưa hẹn lịch được. Microsoft
  đã ngừng phát triển công cụ này, tuy Windows 11 vẫn còn. Phần này mới chạy với `wbadmin` giả trong test, phải thử
  cả tạo ảnh lẫn dựng lại trên máy ảo trước khi dùng thật.
- Danh sách theo ngày trên cloud chỉ có các bản nằm trong kho v2. Bản chép file và bản `.bkup` không lên cloud.
- Rule tường lửa được thêm hay bật sau lúc sao lưu thì agent để yên và không nhắc tới. Rule đang tắt mà trùng tên với
  rule được tạo lại sẽ mất, và rule có sẵn của Windows khi tạo lại không còn tên nhóm.
- NAT, ánh xạ cổng và ARP tĩnh chỉ được thêm lại, không gỡ mục thừa, vì WSL, Docker và Hyper-V cũng tự tạo các mục này.
- Chưa sao lưu VLAN, card gộp (teaming), VPN và hậu tố DNS của card. Thiết bị mạng mới hỗ trợ MikroTik.
- Router RouterOS 6 đời cũ chỉ có khoá `ssh-rsa` dùng SHA-1. Để còn kết nối được, thư viện paramiko giữ ở bản 4.
- Cảnh báo chỉ hiện trong app và gửi qua Telegram, chưa có email.
- File `.exe` đóng gói chưa có chữ ký số. Tải bằng trình duyệt thì Windows SmartScreen hỏi trước khi cho chạy, còn máy
  bật Smart App Control thì chặn hẳn. Công ty có chứng chỉ ký mã thì nên ký trước khi phát cho các máy.

## Chạy thử nhanh trên một máy

Chạy `install.bat console` trước, rồi mở PowerShell tại thư mục mã nguồn. Kho v2 và lệnh `python -m core` dùng được
ngay, không cần server:

```powershell
$env:PYTHONIOENCODING = "utf-8"
New-Item -ItemType Directory -Force D:\ThuBackup | Out-Null
Set-Content D:\ThuBackup\mat_khau.txt "anhduy7755" -Encoding UTF8
$PW = "D:\ThuBackup\mat_khau.txt"; $KHO = "D:\ThuBackup\kho"
.venv\Scripts\python -m core init --repo $KHO --password-file $PW
.venv\Scripts\python -m core backup --repo $KHO --password-file $PW C:\Users\Public\Documents
.venv\Scripts\python -m core backup --repo $KHO --password-file $PW C:\Users\Public\Documents   # lần 2 gửi 0 byte
.venv\Scripts\python -m core snapshots --repo $KHO --password-file $PW
.venv\Scripts\python -m core restore --repo $KHO --password-file $PW latest --target D:\ThuBackup\khoi_phuc
.venv\Scripts\python -m core check --repo $KHO --password-file $PW               # giải mã và kiểm từng mẩu
```

Mật khẩu kho ở trên cũng là mật khẩu mặc định `anhduy7755`, ai đọc trang này cũng biết. Dùng thật thì thay bằng chuỗi
riêng trước khi chạy `core init`, vì kho tạo xong không có lệnh đổi mật khẩu.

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
               long-poll và kênh điều khiển, cloud.py lo S3 Object Lock, cloud_days.py danh sách theo ngày,
               cloud_kho.py đọc thẳng từ cloud, ngoài ra có lịch, RPO, thông báo
agent/         vòng nhận việc, chạy nhiều tác vụ, chép file, cổng chặn, cấu hình Windows, tự khôi phục mạng, router,
               ảnh hệ điều hành
kho/           API kho v2 chỉ cho thêm
core/          chia mẩu, mã hoá, pack, kho, cổng chặn bất thường, CLI (python -m core)
shared/        cấu hình, CSDL SQLite, mã hoá file .bkup
config/        mẫu lịch giới hạn tốc độ gửi (JSON)
deploy/        cài server và agent (SYSTEM, tường lửa), cài kho (Caddy mTLS, NTFS chặn xoá), đóng gói .exe;
               common/ khoá quyền thư mục cài đặt, đăng ký tác vụ chạy nền
scripts/       sao lưu và kiểm tra SQL Server
```
