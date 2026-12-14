# Góp ý của thầy: mạng, router, sao lưu file

Ba yêu cầu của thầy và cách hệ thống đáp ứng:

| Yêu cầu | Làm gì | Ở đâu |
|---|---|---|
| Làm sâu vào backup **mạng và router** | Thêm 3 thành phần mới cho máy Windows và sao lưu **router MikroTik thật** qua SSH | `agent/router_win.py`, `agent/mikrotik.py`, trang web **Mạng** |
| Backup file lưu về **nơi chỉ định**, **thay thế** bản cũ hoặc lưu bản mới | Thành phần "files" chép nguyên file/thư mục ra nơi người dùng chọn | `agent/file_copy.py`, trang **Sao lưu** |
| Mạng lưu được **nhiều profile**, **thêm** profile mới, **xoá** profile dư | Trang **Mạng › Profile mạng**: chụp, nhập tay, nhập JSON, xem, sửa, áp (chạy thử trước), xuất JSON, xoá | `server/netstore.py`, `agent/netplan.py` |

## 1. Mạng và router

### Máy Windows làm router (thành phần mới)

| Thành phần | Ghi nhận | Khôi phục |
|---|---|---|
| `router` | IP forwarding từng card (IPv4/IPv6), `IPEnableRouter`, NAT (`Get-NetNat`) + ánh xạ cổng tĩnh, ARP tĩnh, toàn bộ persistent route IPv4 + IPv6 kèm tên card, bảng định tuyến đang chạy (`route print`, để đối chiếu), trạng thái RRAS | `netsh ... forwarding=`, `reg add IPEnableRouter`, `New-NetNat`, `Add-NetNatStaticMapping`, `netsh ... add neighbors`, `netsh ... add route ... store=persistent` |
| `wifi` | Profile Wi-Fi (`netsh wlan export profile key=clear`) | `netsh wlan add profile` |
| `proxy` | Proxy WinHTTP + proxy người dùng (Internet Settings) | `netsh winhttp set/reset proxy`, `Set-ItemProperty` |

Mọi giá trị đọc từ bản sao lưu đều qua `safe_arg` (chống chèn lệnh) hoặc được bọc chuỗi PowerShell.
Ghi nhận chạy trong **một** tiến trình PowerShell (~5 giây trên máy thử).

### Router MikroTik (thiết bị thật)

Mỗi lần sao lưu agent SSH vào router và lấy:

* **.rsc** – `/export show-sensitive terse` (RouterOS 6 tự lùi về `/export terse`): đọc được, **so sánh** được giữa hai lần (bỏ dòng ngày giờ đầu file).
* **.backup** – `/system backup save` rồi tải về qua SFTP, xoá file tạm trên router.

Khôi phục: **nạp .backup** (y nguyên, router khởi động lại) hoặc **nhập .rsc** (`/import`, gộp vào cấu hình đang có).

An toàn:

* Mật khẩu router mã hoá AES-256-GCM trên server (khoá suy từ `SECRET_KEY`), không bao giờ trả lại web, không nằm trong bảng `jobs` – chỉ gắn vào job lúc agent nhận việc.
* Ghi nhớ **vân tay khoá SSH** ở lần kết nối đầu; khoá đổi thì từ chối (chống giả mạo router).
* File router lưu trong kho theo kiểu **chỉ thêm** (`storage/user_<id>/routers/<id>/`), không ghi đè.

Không có router thật để demo:

```
python deploy\demo\mikrotik_gia_lap.py --port 2222
```

Trên web: **Mạng › Router MikroTik › Thêm thiết bị**: `127.0.0.1`, cổng `2222`, `admin` / `admin123`.
(`--ros6` để giả lập RouterOS 6.)

## 2. Profile mạng

* **Chụp cấu hình hiện tại**: agent ghi nhận các thành phần được chọn và lưu thành profile có tên.
* **Nhập tay**: card (DHCP hoặc IP/mask/gateway/DNS) và route tĩnh; server kiểm tra từng địa chỉ.
* **Nhập file JSON**: file xuất từ web hoặc từ `python -m agent.netplan export`.
* **Áp**: agent so profile với máy hiện tại, **chỉ chạy bước khác biệt**. *Chạy thử* hiện đúng các lệnh sẽ chạy.
  Máy khác tên card thì ghép card trong hộp thoại (mặc định ghép theo MAC rồi theo tên).
* **Xoá** profile dư; **chụp lại** profile kiểu chụp; **xuất JSON**.
* Wi-Fi (chứa mật khẩu) không lưu trong profile, chỉ có trong bản sao lưu mã hoá.

## 3. Sao lưu file kiểu sao chép

* Chọn **nguồn** (file và/hoặc thư mục) và **nơi lưu** trên máy agent.
* Thư mục vẫn là thư mục (`E:\Backup\TaiLieu\...`), file vẫn giữ đuôi (`E:\Backup\baocao.docx`).
  Chỉ chép 1 file và nơi lưu có đuôi file thì chép đúng vào tên đó.
* Đã có bản cũ:
  * **Thay thế bản cũ** – chép vào tên tạm, xong mới đổi tên và xoá bản cũ (lỗi hay huỷ giữa chừng vẫn còn bản cũ).
  * **Lưu thành bản mới** – thêm ngày giờ: `baocao_20261212_153000.docx`, `TaiLieu_20261212_153000\`.
* Khôi phục: chép ngược từ nơi lưu về chỗ cũ (hoặc thư mục khác), chạy thử được, chỉ xoá file thừa khi bật tuỳ chọn.
* Lịch sao lưu cũng có nơi lưu + chế độ.

Lưu ý: bản sao chép **không** mã hoá, **không** khử trùng lặp và **không** qua cổng chặn bất thường như kho v2.
Job không có nơi lưu (lịch tạo trước bản này, CLI, diễn tập v2) vẫn chạy theo cách cũ (.bkup / kho v2).

## Kiểm thử

`tests/test_mang_router_copy.py` – sao chép/thay thế/bản mới/huỷ giữa chừng/khôi phục, profile (nhập tay, chụp, chạy thử áp có ghép card, xoá),
kế hoạch router Windows (forwarding, NAT, ARP, route IPv6, proxy, chặn giá trị độc hại), MikroTik đầu-cuối qua web → agent → router giả lập
(kiểm tra kết nối, 2 lần sao lưu + so sánh, nạp .backup, nhập .rsc, sai mật khẩu), lịch có nơi lưu.
