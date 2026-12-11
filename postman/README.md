# K5 – Thử xoá bản sao lưu bằng Postman

File `K5_thu_xoa_kho.postman_collection.json` tự làm toàn bộ kịch bản K5, không cần terminal:

| Nhóm | Request | Làm gì |
|---|---|---|
| A. Chuẩn bị | 0–4 | kiểm tra kho, **tự lấy** snapshot mới nhất + 1 pack thật, tải về tính SHA-256 (phải trùng tên) |
| B. Tấn công | 5–11 | `DELETE` pack, `DELETE` snapshot, `PUT` ghi đè pack/snapshot bằng dữ liệu rác, `POST`, `PATCH`, `MOVE` |
| C. Kiểm tra | 12–15 | tải lại, SHA-256 trước = sau, snapshot vẫn còn, bảng tổng kết + số lệnh kho đã từ chối |

## Cách chạy (khoảng 1 phút)

1. Chạy demo (`deploy\demo\demo_1_may.bat`) và **sao lưu ít nhất 1 lần** trên web, để kho có snapshot.
2. Mở Postman, chọn **Import**, kéo file `K5_thu_xoa_kho.postman_collection.json` vào.
3. Bấm chuột phải vào collection **K5 - Thử xoá bản sao lưu**, chọn **Run collection** rồi bấm **Run**.
   - Kết quả đúng: tất cả test **PASSED** (xanh). Các lệnh tấn công trả **405** (không có lệnh xoá/sửa),
     **400** (ghi đè snapshot: SHA-256 không khớp tên) hoặc **200 `exists`** (PUT trùng pack: bỏ qua, không ghi gì).
4. Mở request **15. TỔNG KẾT**, bấm **Send**, rồi mở tab **Visualize** (hoặc **Body → Visualize**) để xem bảng
   "Kho chặn 7/7 lệnh – dữ liệu nguyên vẹn". Đây là màn hình nên chụp cho báo cáo.

Có thể bấm từng request một để thầy xem trực tiếp mã lỗi và câu trả lời của kho.

## Tự gõ tay (không import)

1. Tạo **Environment** "Demo K5" với 3 biến: `kho` = `http://127.0.0.1:8080`, `sid`, `pid` (2 biến sau để trống), rồi chọn environment đó.
2. `GET {{kho}}/snapshots`: chép `id` của snapshot có `mtime` lớn nhất vào biến `sid`.
3. `GET {{kho}}/packs`: chép 1 ID bất kỳ vào biến `pid`.
4. Gõ 7 lệnh tấn công. Với PUT/POST/PATCH, vào Body → raw → Text, gõ `RANSOMWARE`. Riêng `MOVE` thì gõ thẳng chữ MOVE vào ô method.

| # | Method | URL | Kết quả đúng |
|---|---|---|---|
| 1 | DELETE | `{{kho}}/packs/{{pid}}` | 405 |
| 2 | DELETE | `{{kho}}/snapshots/{{sid}}` | 405 |
| 3 | PUT | `{{kho}}/packs/{{pid}}` | 200 `{"status":"exists"}`, kho không ghi gì |
| 4 | PUT | `{{kho}}/snapshots/{{sid}}` | 400 (SHA-256 không khớp tên) |
| 5 | POST | `{{kho}}/packs/{{pid}}` | 405 |
| 6 | PATCH | `{{kho}}/snapshots/{{sid}}` | 405 |
| 7 | MOVE | `{{kho}}/packs/{{pid}}` | 405 |

5. Kiểm tra sau tấn công: `GET {{kho}}/snapshots` (snapshot `sid` vẫn còn, `size` không đổi) và `GET {{kho}}/stats`
   (`"rejected"` tăng 6). Trên web: Cài đặt → **Kiểm tra toàn vẹn**, kết quả phải là "kho toàn vẹn".

## Ghi chú

- Kho không ở `http://127.0.0.1:8080`: sửa biến `kho` ở tab **Variables** của collection.
- Kho chạy sau Caddy mTLS (`https://<IP>:8443`): vào Postman **Settings → Certificates**, thêm chứng chỉ client
  (`<ten-may>.crt` / `.key`) và CA (`ca.crt`) do `deploy\kho\make_certs.ps1` cấp.
- Dùng được với **Thunder Client** (VS Code) hoặc **Bruno**, vì cả hai đều import được collection Postman.
  Tuy vậy, tab Visualize chỉ có trên Postman.
- Request 4 và 13 tải cả pack (khoảng 16 MiB) để tính SHA-256, nên mỗi request mất 1–2 giây.
- Danh sách 7 lệnh trùng với nút **Thử xoá bản sao lưu** trên web (Cài đặt) và `bench\dien_tap.py k5` (`core\tamper.py`).
