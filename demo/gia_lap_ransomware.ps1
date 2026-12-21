<#
.SYNOPSIS
    Gia lap ransomware tren thu muc demo (CHI thu muc do tao_du_lieu.ps1 tao).

.DESCRIPTION
    - Ghi de $SoFile file van ban bang byte ngau nhien, doi duoi thanh .locked, xoa file goc.
    - Them thu tong tien DOC_NGAY_DE_LAY_LAI_DU_LIEU.txt.
    - Sua file moi ~bks_canary.txt (bo qua bang -GiuFileMoi de thay cong chan van bat duoc nho ti le
      file bi ma hoa).
    Khong dong toi file nao ngoai thu muc demo. Muon lam lai: chay tao_du_lieu.ps1 (dua ve trang thai sach)
    hoac khoi phuc tu ban sao luu trong app.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File demo\gia_lap_ransomware.ps1
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File demo\gia_lap_ransomware.ps1 -GiuFileMoi
#>
[CmdletBinding()]
param(
    [string]$Dir = '',
    [int]$SoFile = 25,
    [switch]$GiuFileMoi
)
$ErrorActionPreference = 'Stop'
if (-not $Dir) { $Dir = if (Test-Path 'D:\DemoData') { 'D:\DemoData' } else { 'C:\DemoData' } }
$Dir = [IO.Path]::GetFullPath($Dir)
if (-not (Test-Path (Join-Path $Dir '.bks_demo'))) {
    throw "Khong thay $Dir\.bks_demo. Script chi chay tren thu muc do demo\tao_du_lieu.ps1 tao."
}
$note = 'DOC_NGAY_DE_LAY_LAI_DU_LIEU.txt'
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
$targets = @(Get-ChildItem -LiteralPath $Dir -Recurse -File -Filter *.txt |
    Where-Object { $_.Name -notlike '~bks_canary*' -and $_.Name -ne $note } | Select-Object -First $SoFile)
if (-not $targets) { throw "Khong con file .txt nao de ma hoa trong $Dir (chay tao_du_lieu.ps1 de lam lai)." }

foreach ($f in $targets) {
    $b = New-Object byte[] ([Math]::Max([int]$f.Length, 4096))
    $rng.GetBytes($b)
    [IO.File]::WriteAllBytes($f.FullName + '.locked', $b)
    Remove-Item -LiteralPath $f.FullName -Force
}
[IO.File]::WriteAllText((Join-Path $Dir $note),
    "TOAN BO DU LIEU CUA BAN DA BI MA HOA.`r`n(Day chi la file gia lap trong buoi demo he thong sao luu.)`r`n")
if (-not $GiuFileMoi) {
    Add-Content -LiteralPath (Join-Path $Dir '~bks_canary.txt') -Value 'da bi sua'
}

Write-Host ("Da ma hoa {0} file thanh .locked trong {1}" -f $targets.Count, $Dir)
Write-Host ("File moi  : {0}" -f $(if ($GiuFileMoi) { 'giu nguyen' } else { 'DA BI SUA' }))
Write-Host "Bay gio bam 'Sao luu ngay' trong app: cong chan phai dung job va bao CONG CHAN BAT THUONG."
