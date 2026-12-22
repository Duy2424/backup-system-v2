# Kịch bản demo theo thứ tự tối ưu

Thứ tự đi theo một câu chuyện: **vận hành bình thường → bị tấn công → khôi phục → mất trắng máy chủ → cứu từ cloud**.
Bước sau dựa trên kết quả bước trước: phải có bản sao tốt thì mới khôi phục sau ransomware được, phải có bản v2 trong kho
thì mới đẩy cloud được, phải đẩy cloud rồi mới diễn tập mất trắng được. Phần dễ hỏng (mạng, cloud) làm sẵn trước giờ demo.

Cài đặt 2 máy (kho + server) xem [HUONG_DAN_2_MAY.md](HUONG_DAN_2_MAY.md). Dưới đây `IP_KHO` là IP máy kho,
`C:\backup-secrets\kho.txt` là file mật khẩu kho. Mọi lệnh và script đi kèm nằm trong [LENH_DEMO.md](LENH_DEMO.md)
và thư mục `demo\`. Dữ liệu demo để ở `D:\DemoData`.

---

## PHẦN A. Làm trước giờ demo (khoảng 30–45 phút, khán giả chưa xem)

1. **Cài và chạy theo HUONG_DAN_2_MAY.md, mục 1 → 4**: kho chạy, server chạy với `BACKUP_KHO_URL`, app đăng nhập
   được, agent (cửa sổ Administrator) đã đăng ký, cột engine là **V2**.
2. **Tạo dữ liệu demo** trên máy chạy agent (PowerShell thường): 40 file văn bản, file mồi và 1 GB dữ liệu
   ngẫu nhiên. Chạy lại lệnh này bất cứ lúc nào để đưa thư mục về trạng thái sạch khi tập.

   ```powershell
   powershell -ExecutionPolicy Bypass -File demo\tao_du_lieu.ps1 -Dir D:\DemoData -SizeGB 1
   ```

3. **Sao lưu lần đầu** (Sao lưu ngay → máy demo → tick *Thư mục dữ liệu* + vài mục *Cấu hình mạng* → nguồn
   `D:\DemoData` → *Đưa vào kho tập trung*). Chờ **Sao lưu v2 xong**. Lần đầu gửi ~1 GB nên làm trước cho đỡ chờ.
   Đẩy lên cloud lần đầu cũng nên làm luôn ở bước 4, để lúc demo chỉ còn phần mới.
4. **Cloud**: tạo bucket B2 có Object Lock, điền trang **Cloud bất biến**, chọn `COMPLIANCE`, giữ **1 ngày**, bấm
   **Lưu cấu hình** → **Thử kết nối** phải báo `Object Lock BẬT`. Chưa bấm đẩy.
5. (Tuỳ chọn) **Telegram**: Cài đặt → nhập bot, tick *Gửi cảnh báo* → **Gửi tin thử**. Để điện thoại cạnh màn hình.
6. **Chuẩn bị cửa sổ**: app quản trị toàn màn hình; một PowerShell ở thư mục code; Explorer mở `D:\DemoData`;
   trên máy kho để cửa sổ kho đang chạy (thấy log ghi khi agent gửi).
7. **Xác nhận lần cuối**: Tổng quan có RPO **xanh**, máy **trực tuyến**, không có cảnh báo đỏ (nếu có thì bấm
   *Bình thường* ở trang Sự kiện để màn hình sạch).

---

## PHẦN B. Trình diễn (khoảng 20–25 phút)

### 1. Kiến trúc (1–2 phút)
Chiếu sơ đồ *Luồng hoạt động* trong README. Nhấn 3 ý: agent không mở cổng nào; khoá mã hoá nằm ở máy agent, server và
kho không đọc được dữ liệu; kho chỉ cho thêm, cloud bị khoá cứng.

### 2. Giám sát và quản lý máy (2 phút) — `Ctrl+1`, `Ctrl+2`
- **Tổng quan**: RPO theo từng máy (xanh / vàng / đỏ), tác vụ đang chạy, sự kiện gần đây.
- **Máy trạm → Thêm máy → Tạo mã đăng ký**: chỉ cho thấy mã `dk_…` chỉ hiện một lần, có hạn và số lượt; server chỉ
  giữ SHA-256. Không cần đăng ký máy mới tại chỗ, bấm **Đóng**.

### 3. Sao lưu và khử trùng lặp (3 phút) — `Ctrl+N`
- Sửa **một** file trong `D:\DemoData\HopDong`, rồi **Sao lưu ngay** với đúng cấu hình như phần A.
- Trang **Tác vụ**: `Sao lưu v2 xong: … mẩu mới X/Y` trong vài giây. X rất nhỏ so với Y, vì agent chỉ gửi mẩu kho
  còn thiếu. Đây là lúc nói về FastCDC, AES-256-GCM, pack 16 MiB.
- (Tuỳ chọn) Mở thư mục `packs` trên máy kho: tên file là mã băm, mở ra chỉ thấy dữ liệu mã hoá.

### 4. Xem file và tải từng file (2 phút) — `Ctrl+6`
**Bản sao lưu** → chọn bản vừa tạo → **Xem file và tải từng file…** → tìm `hop_dong_1` → tick → chọn thư mục đích
(vd `D:\TaiVe`) → **Tải về**. Nhấn: nội dung chỉ được giải mã tại máy nhận, không giải mã trên server hay cloud.

### 5. Kho chỉ cho thêm (1 phút)
Trong PowerShell:

```powershell
curl.exe -i -X DELETE http://IP_KHO:8080/snapshots/bat-ky
```

Phải thấy `405` và thông báo "Kho chỉ cho THÊM". Kẻ chiếm được server cũng không ra lệnh xoá kho qua API được.

### 6. Tấn công ransomware (3 phút) — cao trào
Chạy giả lập (chỉ đụng tới thư mục demo): mã hoá 25 file thành `.locked`, thả thư tống tiền, sửa file mồi.

```powershell
powershell -ExecutionPolicy Bypass -File demo\gia_lap_ransomware.ps1 -Dir D:\DemoData
```

Thêm `-GiuFileMoi` để không sửa file mồi: cổng chặn vẫn bắt nhờ tỉ lệ file bị mã hoá.

Cho xem Explorer: file đã thành `.locked`, không mở được. Bấm **Sao lưu ngay** như cũ. Kết quả cần chỉ ra:
- Tác vụ thất bại với lý do *Phát hiện bất thường* (file mồi bị sửa, tỉ lệ file đáng ngờ cao).
- Trang **Sự kiện** có cảnh báo đỏ, khay hệ thống bật thông báo, Telegram nhận tin (nếu đã cấu hình).
- Bản sao cũ **không bị ghi đè**: trang Bản sao lưu vẫn còn bản ở bước 3.

Bấm **Sự cố** trên cảnh báo để ghi nhận.

### 7. Khôi phục sau tấn công (3 phút)
**Bản sao lưu** → chọn bản ở bước 3 (trước tấn công) → **Khôi phục…** → đích là `D:\DemoData`:
1. Tick **Xoá file thừa** (để dọn file `.locked`). **Không** tick *Áp lại cấu hình hệ thống* trên máy đang demo:
   đổi IP / tường lửa giữa buổi có thể làm mất kết nối.
2. **Chạy thử (không ghi gì)**: cho xem số file sẽ thêm / ghi đè / xoá.
3. **Khôi phục** → mở Explorer: file gốc trở lại, `.locked` biến mất, file mồi về nội dung cũ.

### 7b. Áp lại cấu hình mạng (3 phút, tuỳ chọn)
Dùng bộ `demo\mang\`: `tao_11_wifi.bat` thêm Wi-Fi test (Admin, một lần) → `check_all.bat` xem cấu hình → sao lưu
**Toàn bộ** → `doi_all.bat` đổi (Admin) → `check_all.bat` → khôi phục có tick **Áp lại cấu hình hệ thống** →
`check_all.bat`. Trình tự và lưu ý ở mục 9 của [LENH_DEMO.md](LENH_DEMO.md).

### 8. Phát hiện hỏng dữ liệu trong kho (2 phút, tuỳ chọn)
Làm trên **bản chép** của kho, không đụng kho thật (trên máy kho, PowerShell ở thư mục code):

```powershell
Copy-Item C:\kho-v2 D:\kho-thu -Recurse
$p = Get-ChildItem D:\kho-thu\packs -Recurse -File | Select-Object -First 1
$b = [IO.File]::ReadAllBytes($p.FullName); $b[100] = $b[100] -bxor 1; [IO.File]::WriteAllBytes($p.FullName, $b)
.venv\Scripts\python -m core check --repo D:\kho-thu --password-file C:\backup-secrets\kho.txt
```

Lật đúng 1 bit, `check` phải báo pack hỏng. Demo xong xoá `D:\kho-thu`.

### 9. Cloud bất biến (3 phút) — `Ctrl+9`
Trang **Cloud bất biến**:
1. **Đẩy lên cloud ngay** → mở B2 *Browse Files*: thấy `kho/config` (ổ khoá), `packs`, `snapshots`.
2. **Kiểm tra cloud** → so từng file kho với cloud, đọc chế độ khoá thực tế.
3. **Thử xoá bản đang khoá** → phải báo **BỊ TỪ CHỐI như mong đợi**. Đây là câu trả lời cho "ransomware có xoá được
   bản sao lưu không". Đừng dùng nút Delete trên web B2 để minh hoạ: nút đó chỉ ẩn file.

### 10. Diễn tập mất trắng máy chủ (3 phút) — kết thúc
Cloud bất biến → **Dựng lại kho từ cloud…** → thư mục trống `D:\kho-tu-cloud`. Xong thì chứng minh kho dựng lại dùng
được:

```powershell
.venv\Scripts\python -m core snapshots --repo D:\kho-tu-cloud --password-file C:\backup-secrets\kho.txt
```

Phải thấy đủ các bản (kể cả bản trước tấn công). Muốn chạy hẳn thành kho: `python -m kho --kho D:\kho-tu-cloud --port 8081`.

### 11. Chốt (1–2 phút)
Bảng *Sức chứa và kiểm thử áp lực* trong README: 200 máy, 2.000 tác vụ trong 55 giây, 0 mất / 0 nhầm máy. Bộ test
tự động chạy bằng `.\tasks.ps1 test`; GitHub Actions đóng gói hai file `.exe` khi gắn tag. Mở phần hỏi đáp.

---

## Khi có sự cố giữa buổi

| Sự cố | Xử lý nhanh |
|---|---|
| Mất Internet, không vào được B2 | Bỏ bước 9–10, chạy `powershell -ExecutionPolicy Bypass -File tasks.ps1 test -K cloud` (S3 giả lập, cần `install.bat dev`) để chứng minh Object Lock và dựng lại từ cloud |
| Máy kho mất kết nối | Kiểm tra `Invoke-RestMethod http://IP_KHO:8080/health`; xem bảng *Lỗi hay gặp* trong HUONG_DAN_2_MAY.md |
| Agent không nhận việc | Cửa sổ agent phải là Administrator và còn chạy; app hiện máy *ngoại tuyến* thì Ctrl+C rồi chạy lại agent |
| Sao lưu ở bước 6 lại thành công | Thư mục có dưới 20 file, hoặc chưa sửa file mồi; kiểm tra lại bước tạo dữ liệu |
| Màn hình còn cảnh báo cũ | Trang Sự kiện → **Bình thường** trên từng cảnh báo trước khi bắt đầu |

## Dọn dẹp sau demo
- Xoá `D:\DemoData`, `D:\TaiVe`, `D:\kho-thu`, `D:\kho-tu-cloud`; gỡ mục `demo\mang\doi_*.bat` thêm vào
  (mục 13 của [LENH_DEMO.md](LENH_DEMO.md)).
- Trên B2: xoá application key đã dùng (file trên bucket tự hết khoá sau 1 ngày).
- Đổi mật khẩu admin, xoá `instance\admin_password.txt`.
