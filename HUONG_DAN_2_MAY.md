# Hướng dẫn demo trên 2 máy: MÁY KHO + MÁY SERVER (+ cloud bất biến)

```
 Máy SERVER (IP_SERVER)                                Máy KHO (IP_KHO)
 ┌───────────────────────────────┐                     ┌────────────────────────────┐
 │ server :5000                  │  BACKUP_KHO_URL     │ kho :8080                  │
 │ app quản trị (Backup Console) │ ──────────────────► │ dữ liệu: C:\kho-v2         │
 │ agent (máy cần sao lưu)       │                     └────────────────────────────┘
 └───────────────┬───────────────┘
                 │ đẩy bản sao (chỉ thêm, Object Lock)
                 ▼
          Cloud S3 (Backblaze B2 / AWS S3 / Wasabi)
```

- Agent gửi dữ liệu **qua server** (`V2_REPO=server`), server chuyển tiếp sang kho. Agent không gọi thẳng kho.
- Kho chỉ cần cho **máy server** gọi tới (cổng 8080).
- Cloud do **server** đẩy lên: server đọc kho qua `BACKUP_KHO_URL` rồi đẩy sang S3.

Trong hướng dẫn: `IP_KHO`, `IP_SERVER` là IP thật của từng máy; `THU_MUC_CODE` là thư mục chứa mã nguồn trên máy đó.

---

## 0. Trước khi bắt đầu (đọc kỹ - phần lớn lỗi khi demo nằm ở đây)

1. **Dùng PowerShell, không dùng Command Prompt (cmd).** Mọi lệnh dưới đây là lệnh PowerShell (`New-Item`,
   `Set-Content`, `$env:...`). Gõ trong cmd sẽ báo `is not recognized`. Đang ở cmd thì gõ `powershell` để chuyển.
2. **Luôn `cd` vào thư mục code trước khi chạy lệnh.** Dấu nhắc `PS C:\WINDOWS\system32>` là chưa `cd`; chạy
   `.venv\Scripts\python` ở đó sẽ báo `The module '.venv' could not be loaded`. Cửa sổ **Run as administrator** luôn mở
   ở `system32`, nên cũng phải `cd` lại.
3. **Đường dẫn có dấu cách / chữ có dấu thì đặt trong ngoặc kép**, ví dụ:
   `cd "C:\Users\ten\OneDrive\Máy tính\backup-system-v2-main"`. Để code trên Desktop vẫn chạy demo được; nếu
   `install.bat` lỗi vì đường dẫn có dấu thì chép thư mục ra `C:\BackupSystem`.
4. **Thay chữ `IP_KHO` / `IP_SERVER` bằng IP thật**, đừng gõ nguyên chữ. Lấy IP bằng `ipconfig`: dòng
   `IPv4 Address` của card đang dùng (Wi-Fi hoặc Ethernet). Bỏ qua các card `VMware` / `VirtualBox`. Hai máy cùng
   LAN thì IP thường cùng dạng `192.168.1.x`. Khác mạng thì cài Tailscale cả hai máy và dùng IP `100.x.y.z`.
5. **Lệnh nào ghi "Administrator"** thì mở PowerShell bằng chuột phải → **Run as administrator** (thanh tiêu đề có
   chữ `Administrator:`).

## 1. Cài đặt (làm trên CẢ HAI máy)

Cài Python 3.11 từ python.org (tick **Add to PATH**). Chép mã nguồn sang máy, mở PowerShell:

```powershell
cd "THU_MUC_CODE"
```
```powershell
.\install.bat
```

Máy server (nơi mở app quản trị) chạy thêm:

```powershell
.\install.bat console
```

## 2. Máy KHO

PowerShell thường, trong thư mục code. Mật khẩu kho: **giữ kỹ**, mất là không giải mã được bản sao lưu; nên đổi
chuỗi ví dụ dưới đây.

```powershell
New-Item -ItemType Directory -Force C:\backup-secrets | Out-Null
```
```powershell
Set-Content C:\backup-secrets\kho.txt "mot-mat-khau-kho-dai-va-kho-doan" -Encoding UTF8
```
Khởi tạo kho (chỉ làm 1 lần):
```powershell
.venv\Scripts\python -m core init --repo C:\kho-v2 --password-file C:\backup-secrets\kho.txt
```

Mở cổng 8080 **chỉ cho máy server** (PowerShell **Administrator**). Có thể cho cả IP LAN lẫn IP Tailscale của máy
server, cách nhau bằng dấu phẩy:

```powershell
New-NetFirewallRule -DisplayName "BackupSystem - Kho 8080 tu server" -Direction Inbound -Protocol TCP -LocalPort 8080 -RemoteAddress IP_SERVER -Action Allow
```

Chạy kho (để cửa sổ này mở suốt buổi demo):

```powershell
.venv\Scripts\python -m kho --kho C:\kho-v2 --host 0.0.0.0 --port 8080
```

- Kho in cảnh báo "không chỉ loopback": bình thường khi demo.
- Nếu Windows hỏi có cho Python vào mạng không mà bấm **Allow**, Windows tự tạo rule `python.exe` cho **mọi máy**
  trong mạng đó. Demo thì được; triển khai thật dùng cách B ở cuối.

## 3. Máy SERVER

**Cửa sổ 1 - server.** Kiểm tra tới được kho, phải thấy `initialized : True`:

```powershell
cd "THU_MUC_CODE"
```
```powershell
Invoke-RestMethod http://IP_KHO:8080/health
```

Chạy server, trỏ tới kho (đặt biến và chạy **trong cùng một lệnh / cùng cửa sổ**; để cửa sổ này mở):

```powershell
$env:BACKUP_KHO_URL = "http://IP_KHO:8080"; .venv\Scripts\python -m server
```

Lần đầu server tự sinh **mật khẩu admin ngẫu nhiên**: in ra màn hình (`Mật khẩu admin lần đầu: ...`) và lưu ở
`instance\admin_password.txt` (dạng `admin / <mật khẩu>`). Đăng nhập xong nên đổi mật khẩu và xoá file này.

**Cửa sổ 2 - app quản trị:**

```powershell
cd "THU_MUC_CODE"
```
```powershell
.venv\Scripts\python -m desktop
```

Địa chỉ server `http://127.0.0.1:5000`, tài khoản `admin`. Trang **Kho dữ liệu** phải hiện kho ở
`http://IP_KHO:8080`.

## 4. Agent (chạy ngay trên máy server)

1. App: **Máy trạm → Thêm máy → Tạo mã đăng ký**, chép mã `dk_...` (mã chỉ hiện một lần). Đóng cửa sổ bằng nút
   **Đóng** ở đáy (hoặc phím `Esc`).
2. Máy server cũng cần file mật khẩu kho, **giống hệt** máy kho. Tạo bằng đúng lệnh `New-Item` + `Set-Content` ở
   mục 2 với cùng mật khẩu, hoặc chép file `C:\backup-secrets\kho.txt` sang.
3. Mở `agent\agent_config.txt` và **sửa các dòng có sẵn** thành:
   ```
   SERVER_URL=http://127.0.0.1:5000
   AGENT_TOKEN=dk_...
   ENGINE=v2
   V2_REPO=server
   V2_PASSWORD_FILE=C:\backup-secrets\kho.txt
   ```
   - `SERVER_URL`: agent chạy cùng máy server thì để `http://127.0.0.1:5000`; agent ở máy khác thì dùng
     `http://IP_SERVER:5000` (và mở cổng 5000 trên máy server, xem cuối mục này).
   - **Sửa dòng có sẵn, đừng dán thêm dòng mới**: file đã có `ENGINE=v1`, `V2_REPO=`... ở phía dưới; khoá nào lặp
     lại thì dòng sau thắng. Để nguyên `ENGINE=v1` thì bản sao lưu **không vào kho v2**.
   - **Đừng dán cả dòng vào sau dấu `=`** của dòng cũ (thành `V2_PASSWORD_FILE=V2_PASSWORD_FILE=...`): agent sẽ báo
     `[Errno 22] Invalid argument`.
   - **Không ghi chú ở cuối dòng**: file chỉ bỏ qua dòng bắt đầu bằng `#`; phần `# ...` sau giá trị bị coi là một
     phần của giá trị.

   Kiểm tra nhanh:
   ```powershell
   Select-String -Path agent\agent_config.txt -Pattern "^(SERVER_URL|ENGINE|V2_)"
   ```
4. Chạy agent bằng PowerShell **Administrator** (bắt buộc: khoá riêng của máy `instance\agent_identity.json` chỉ
   SYSTEM/Administrators đọc được; cửa sổ thường sẽ báo `Không đọc được ...agent_identity.json`):
   ```powershell
   cd "THU_MUC_CODE"
   ```
   ```powershell
   .venv\Scripts\python -m agent
   ```
   Agent chạy đúng thì đứng chờ việc, không thoát. Sửa `agent_config.txt` xong phải Ctrl+C rồi chạy lại agent.
5. Vài giây sau máy hiện trong app, cột engine là **V2**. Bấm **Sao lưu máy này**. Thành công khi:
   - Trang **Tác vụ** báo `Sao lưu v2 xong`.
   - Trên máy kho, `C:\kho-v2` có thêm thư mục `packs` và `snapshots`; cửa sổ kho in các dòng ghi dữ liệu từ
     `IP_SERVER`.

Agent ở máy thứ ba: mở cổng 5000 trên máy server (PowerShell Administrator):
```powershell
New-NetFirewallRule -DisplayName "BackupSystem - Server 5000" -Direction Inbound -Protocol TCP -LocalPort 5000 -RemoteAddress LocalSubnet -Action Allow
```

## 5. Cloud bất biến (Backblaze B2)

Làm trong app trên máy server, trang **Cloud bất biến**. Cần: kho đang chạy, server chạy với `BACKUP_KHO_URL`, máy
server có Internet, và kho **đã có ít nhất một bản sao lưu v2** (kho rỗng thì không có gì để đẩy).

B2 có gói miễn phí 10 GB và hỗ trợ Object Lock. (MinIO tự dựng cũng dùng được nếu đã có sẵn `minio.exe`: endpoint
`http://IP:9000`, tick **Path-style**; MinIO bản cộng đồng đã ngừng phát hành file chạy sẵn từ cuối 2025.)

### 5.1. Trên web Backblaze B2

1. **Buckets → Create a Bucket**: đặt tên (chữ thường, số, gạch ngang), **Files: Private**,
   **Object Lock: Enable** (chỉ bật được lúc tạo bucket).
2. Mở bucket, ghi lại **Endpoint**, ví dụ `s3.us-east-005.backblazeb2.com`; phần giữa (`us-east-005`) là **region**.
3. **Application Keys → Add a New Application Key**: chọn bucket vừa tạo, **Read and Write**. Chép **keyID** và
   **applicationKey** (chỉ hiện một lần). **Không gửi / chụp màn hình khoá này cho ai**; lộ thì xoá key và tạo key
   mới.

### 5.2. Trong app → Cloud bất biến

| Ô | Giá trị |
|---|---|
| Endpoint | `https://s3.<region>.backblazeb2.com` |
| Region | `<region>`, vd `us-east-005` |
| Bucket | tên bucket |
| Thư mục trên bucket | `kho` |
| Access key | keyID |
| Secret key | applicationKey |
| Path-style (MinIO) | không tick (B2) |
| Kiểm tra chứng chỉ HTTPS | tick |
| Chế độ | `COMPLIANCE` |
| Giữ tối thiểu | **`1 ngày` khi demo** |

> **COMPLIANCE nghĩa là không ai xoá được trước hạn, kể cả chủ tài khoản**, và bucket cũng không xoá được khi còn
> file đang bị khoá. Để 30 ngày thì dữ liệu demo nằm trên cloud 30 ngày.

1. **Lưu cấu hình** (chưa lưu thì banner "Chưa cấu hình cloud" còn hiện và nút đẩy bị mờ).
2. **Thử kết nối** → `Kết nối OK (... ms), Object Lock BẬT, versioning Enabled`. Bucket đã tạo trên web thì **không**
   bấm "Tạo bucket".
3. **Đẩy lên cloud ngay** → trên B2 (**Browse Files**) thấy `kho/config` (có biểu tượng ổ khoá), `kho/keys`,
   `kho/packs`, `kho/snapshots` (snapshot luôn được đẩy sau cùng).
4. **Kiểm tra cloud** → so từng file của kho với cloud, đọc chế độ khoá thực tế.
5. **Thử xoá bản đang khoá** → phải báo **BỊ TỪ CHỐI như mong đợi - file vẫn còn trên cloud**. Đây là phần chứng minh
   ransomware không xoá được bản sao lưu.
   Đừng dùng nút **Delete trên web B2** để chứng minh: nút đó chỉ *ẩn* file (hide marker), nhìn như xoá được nhưng bản
   thật vẫn còn và vẫn bị khoá.
6. **Dựng lại kho từ cloud…** (diễn tập mất trắng server): chọn thư mục **trống** trên máy server, vd
   `C:\kho-tu-cloud`. Chạy thử kho dựng lại ở cổng khác để chứng minh dùng được:
   ```powershell
   .venv\Scripts\python -m kho --kho C:\kho-tu-cloud --port 8081
   ```
7. (Tuỳ chọn) tick **Đẩy kho lên cloud mỗi ngày lúc 02:30** → Lưu cấu hình.

Demo xong: vào B2 xoá application key đã dùng (nhất là khi khoá từng bị lộ).

---

## CÁCH B: triển khai thật (mTLS qua Caddy, chạy nền khi khởi động)

Kho chỉ nghe `127.0.0.1:8080`; từ ngoài chỉ vào được qua Caddy cổng **8443** và phải có chứng chỉ client do CA nội
bộ ký. Server cầm một chứng chỉ client. Nên để mã nguồn ở `C:\BackupSystem` (không để trong Desktop/OneDrive: các
script khoá quyền thư mục và chạy tác vụ nền bằng SYSTEM).

### Máy KHO (PowerShell quyền Administrator, tại `C:\BackupSystem`)

Cần `openssl` (có sẵn khi cài Git for Windows) và `caddy.exe` (tải từ caddyserver.com, ví dụ để ở `C:\tools\caddy.exe`).

```powershell
# 1. Chứng chỉ: CA, chứng chỉ cho Caddy (SAN = IP mà server dùng để gọi kho), chứng chỉ client cho máy server
powershell -ExecutionPolicy Bypass -File deploy\kho\make_certs.ps1 -InitCA
powershell -ExecutionPolicy Bypass -File deploy\kho\make_certs.ps1 -Server -San "IP:IP_KHO"
powershell -ExecutionPolicy Bypass -File deploy\kho\make_certs.ps1 -Client may-server

# 2. Cài kho + Caddy thành tác vụ nền (chạy khi khởi động, chặn xoá bằng NTFS)
powershell -ExecutionPolicy Bypass -File deploy\kho\cai_dat_kho.ps1 -KhoDir D:\kho-v2 -CaddyExe C:\tools\caddy.exe

# 3. Khởi tạo kho (1 lần)
New-Item -ItemType Directory -Force C:\backup-secrets | Out-Null
Set-Content C:\backup-secrets\kho.txt "mot-mat-khau-kho-dai-va-kho-doan" -Encoding UTF8
.venv\Scripts\python -m core init --repo http://127.0.0.1:8080 --password-file C:\backup-secrets\kho.txt

# 4. Tường lửa: chỉ mở 8443 từ máy server
New-NetFirewallRule -DisplayName "BackupSystem - Kho mTLS 8443" -Direction Inbound -Protocol TCP `
    -LocalPort 8443 -RemoteAddress IP_SERVER -Action Allow
```

Dùng Tailscale thì có thể thay bước 4 bằng `deploy\kho\tuong_lua.ps1`. Lưu ý script đó **chặn mọi kết nối vào**
máy kho (trừ 8443/5000 trên card Tailscale), kể cả Remote Desktop và chia sẻ file.

Chép 3 file sau sang máy server, ví dụ vào `C:\BackupSystem\kho-certs\`:

- `deploy\kho\certs\clients\may-server.crt`
- `deploy\kho\certs\clients\may-server.key`
- `deploy\kho\certs\ca.crt`

(Không chép `ca.key`: chỉ để ở máy kho.)

### Máy SERVER (PowerShell quyền Administrator, tại `C:\BackupSystem`)

```powershell
# 1. Kiểm tra mTLS tới kho
curl.exe --cert kho-certs\may-server.crt --key kho-certs\may-server.key --cacert kho-certs\ca.crt https://IP_KHO:8443/health

# 2. Biến môi trường cấp máy (server chạy nền bằng SYSTEM nên đọc biến Machine)
[Environment]::SetEnvironmentVariable("BACKUP_KHO_URL",  "https://IP_KHO:8443", "Machine")
[Environment]::SetEnvironmentVariable("BACKUP_KHO_CERT", "C:\BackupSystem\kho-certs\may-server.crt", "Machine")
[Environment]::SetEnvironmentVariable("BACKUP_KHO_KEY",  "C:\BackupSystem\kho-certs\may-server.key", "Machine")
[Environment]::SetEnvironmentVariable("BACKUP_KHO_CA",   "C:\BackupSystem\kho-certs\ca.crt", "Machine")

# 3. Cài server chạy nền (-AllowLan nếu không dùng Tailscale)
powershell -ExecutionPolicy Bypass -File deploy\server\cai_dat_server.ps1 -PublicUrl http://IP_SERVER:5000 -AllowLan
```

Khởi động lại máy server một lần để tác vụ SYSTEM nhận chắc chắn các biến vừa đặt. Sau đó mở app quản trị, kiểm tra
trang Kho, rồi thêm agent như mục 4 (hoặc bằng `deploy\agent\cai_dat_agent.ps1 -ServerUrl http://IP_SERVER:5000 -Token dk_...`).

---

## Lỗi hay gặp

| Triệu chứng | Nguyên nhân / cách sửa |
|---|---|
| `'New-Item' is not recognized` | Đang ở Command Prompt. Gõ `powershell` rồi chạy lại |
| `The module '.venv' could not be loaded` | Chưa `cd` vào thư mục code (đang ở `C:\WINDOWS\system32`). Nếu đã `cd` mà vẫn lỗi: chưa chạy `install.bat` |
| `New-NetFirewallRule : The address is invalid` | Gõ nguyên chữ `IP_SERVER`. Thay bằng IP thật (hoặc `LocalSubnet`) |
| `Invoke-RestMethod .../health` bị treo | Kho chưa chạy, sai IP, tường lửa chặn, hoặc router Wi-Fi chặn các máy nói chuyện với nhau: thử IP Tailscale |
| `health` trả `initialized: False` | Chưa chạy `core init` ở máy kho |
| App báo "Server không gọi được kho v2" / server vẫn dùng kho `127.0.0.1` | Server chạy mà không có `BACKUP_KHO_URL`: đặt `$env:` trong **cùng lệnh** với lệnh chạy server; cách B khởi động lại máy |
| Agent: `Không đọc được ...agent_identity.json` | Chạy agent trong cửa sổ không phải Administrator |
| Sao lưu thất bại: `[Errno 22] Invalid argument: 'V2_PASSWORD_FILE=...'` | Dòng cấu hình bị lặp tên khoá. Sửa thành đúng `V2_PASSWORD_FILE=C:\backup-secrets\kho.txt` rồi chạy lại agent |
| Sao lưu thành công nhưng kho vẫn `0 pack` | Agent còn `ENGINE=v1`. Sửa `ENGINE=v2`, `V2_REPO=server`, chạy lại agent |
| Agent báo sai mật khẩu kho | File `V2_PASSWORD_FILE` ở máy server khác mật khẩu đã `core init` ở máy kho |
| Không biết mật khẩu admin | Xem màn hình lúc chạy server lần đầu hoặc `instance\admin_password.txt` (đọc bằng cửa sổ cùng quyền với lúc chạy server) |
| Cloud: `Bucket KHÔNG bật Object Lock` | Tạo bucket mới, bật Object Lock ngay lúc tạo |
| Cloud: `Không truy cập được bucket` / AccessDenied | Sai keyID / applicationKey / region, hoặc key không có quyền với bucket |
| Cloud: đẩy xong mà bucket rỗng | Kho chưa có bản sao lưu v2 nào |
| curl mTLS lỗi chứng chỉ (cách B) | SAN của chứng chỉ server không chứa đúng `IP_KHO`: chạy lại `make_certs.ps1 -Server -San "IP:IP_KHO" -Force` rồi khởi động lại task `BackupKhoCaddy` |
