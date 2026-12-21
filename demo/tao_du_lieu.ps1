<#
.SYNOPSIS
    Tao (hoac dua ve trang thai sach) thu muc du lieu demo.

.DESCRIPTION
    - 40 file van ban nho (HopDong\, KeToan\) va file moi ~bks_canary.txt (cong chan can >= 20 file).
    - $SizeGB du lieu ngau nhien trong DuLieuLon\ (mac dinh 1 GB, chia thanh khoi $FileMB MB).
      Du lieu ngau nhien khong nen va khong trung lap duoc: lan sao luu dau gui du, lan sau gui ~0 byte.
    - File danh dau .bks_demo: gia_lap_ransomware.ps1 chi chay tren thu muc co file nay.

    Chay lai bat cu luc nao de dua thu muc ve trang thai sach (xoa *.locked va thu tong tien,
    ghi lai file van ban bi mat). File lon da du kich thuoc thi giu nguyen, khong tao lai.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File demo\tao_du_lieu.ps1
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File demo\tao_du_lieu.ps1 -Dir D:\DemoData -SizeGB 2
#>
[CmdletBinding()]
param(
    [string]$Dir = '',
    [double]$SizeGB = 1,
    [int]$FileMB = 100
)
$ErrorActionPreference = 'Stop'
if (-not $Dir) { $Dir = if (Test-Path 'D:\') { 'D:\DemoData' } else { 'C:\DemoData' } }
$Dir = [IO.Path]::GetFullPath($Dir)
$marker = Join-Path $Dir '.bks_demo'
$note = 'DOC_NGAY_DE_LAY_LAI_DU_LIEU.txt'

if ((Test-Path $Dir) -and -not (Test-Path $marker) -and (Get-ChildItem -LiteralPath $Dir -Force | Select-Object -First 1)) {
    throw "$Dir da co du lieu khong do script nay tao. Chon thu muc khac bang -Dir."
}
if ($SizeGB -lt 0 -or $FileMB -lt 1) { throw 'SizeGB phai >= 0, FileMB phai >= 1' }

$big = Join-Path $Dir 'DuLieuLon'
$total = [long]($SizeGB * 1GB)
$chunk = [long]$FileMB * 1MB
$need = $total
if (Test-Path $big) { $need -= (Get-ChildItem $big -File -Filter *.bin | Measure-Object Length -Sum).Sum }
$root = [IO.Path]::GetPathRoot($Dir)
$free = (New-Object IO.DriveInfo $root).AvailableFreeSpace
if ($need -gt 0 -and $free - $need -lt 2GB) {
    throw ("O {0} con {1:N1} GB, can them {2:N1} GB va chua 2 GB du phong. Dung -Dir sang o khac." -f $root, ($free / 1GB), ($need / 1GB))
}

New-Item -ItemType Directory -Force $Dir, (Join-Path $Dir 'HopDong'), (Join-Path $Dir 'KeToan'), $big | Out-Null
if (-not (Test-Path $marker)) { [IO.File]::WriteAllText($marker, "Thu muc demo cua tao_du_lieu.ps1`r`n") }

# Dua ve trang thai sach neu vua gia lap ransomware
$locked = @(Get-ChildItem -LiteralPath $Dir -Recurse -File -Filter *.locked)
$locked | Remove-Item -Force
Remove-Item -LiteralPath (Join-Path $Dir $note) -Force -ErrorAction SilentlyContinue

function Write-IfDifferent([string]$path, [string]$text) {
    if ((Test-Path -LiteralPath $path) -and [IO.File]::ReadAllText($path) -eq $text) { return 0 }
    [IO.File]::WriteAllText($path, $text)
    return 1
}

$written = 0
foreach ($i in 1..20) {
    $line = "Hop dong so $i giua Cong ty A va Cong ty B. Dieu khoan, gia tri, thoi han thanh toan.`r`n"
    $written += Write-IfDifferent (Join-Path $Dir "HopDong\hop_dong_$i.txt") ($line * 200)
    $line = "Bao cao ke toan thang $i. Doanh thu, chi phi, cong no, ton kho.`r`n"
    $written += Write-IfDifferent (Join-Path $Dir "KeToan\bao_cao_thang_$i.txt") ($line * 200)
}
$written += Write-IfDifferent (Join-Path $Dir '~bks_canary.txt') "File moi cua he thong sao luu. Khong sua, khong xoa.`r`n"

# Du lieu ngau nhien
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
$buf = New-Object byte[] (4MB)
$sw = [Diagnostics.Stopwatch]::StartNew()
$made = 0L
$n = [int][Math]::Ceiling($total / [double]$chunk)
for ($k = 1; $k -le $n; $k++) {
    $size = [Math]::Min($chunk, $total - ($k - 1) * $chunk)
    $path = Join-Path $big ('khoi_{0:D3}.bin' -f $k)
    if ((Test-Path $path) -and (Get-Item $path).Length -eq $size) { continue }
    $fs = [IO.File]::Create($path)
    try {
        $left = $size
        while ($left -gt 0) {
            $len = [int][Math]::Min($buf.Length, $left)
            $rng.GetBytes($buf)
            $fs.Write($buf, 0, $len)
            $left -= $len
            $made += $len
        }
    } finally { $fs.Dispose() }
    Write-Progress -Activity "Tao du lieu ngau nhien" -Status ("{0}/{1}" -f $k, $n) -PercentComplete ([int](100 * $k / $n))
}
Write-Progress -Activity "Tao du lieu ngau nhien" -Completed
# Khoi thua (khi doi SizeGB nho lai)
Get-ChildItem $big -File -Filter 'khoi_*.bin' | Where-Object { [int]($_.BaseName -replace '\D', '') -gt $n } | Remove-Item -Force

$files = @(Get-ChildItem -LiteralPath $Dir -Recurse -File)
$sum = ($files | Measure-Object Length -Sum).Sum
Write-Host ("Thu muc     : {0}" -f $Dir)
Write-Host ("So file     : {0}  (tong {1:N2} GB)" -f $files.Count, ($sum / 1GB))
Write-Host ("Vua ghi     : {0} file van ban, {1:N2} GB ngau nhien trong {2:N1} giay" -f $written, ($made / 1GB), $sw.Elapsed.TotalSeconds)
if ($locked.Count) { Write-Host ("Da don      : {0} file .locked va thu tong tien" -f $locked.Count) }
