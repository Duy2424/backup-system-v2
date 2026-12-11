<#
.SYNOPSIS
    Mo phong mot ngay lam viec tren du lieu DEMO: them 70-100 file, xoa 30-40 file, sua 10 file,
    va them / sua / xoa noi dung ben trong file CSDL 2 GB (ban_hang.mdf).

.DESCRIPTION
    Dung de demo SAO LUU TANG DAN + FastCDC: sau khi chay script, bam "Sao luu ngay" tren web.
    Ket qua mong doi:
      - Snapshot moi thay: ~85 file moi, 10 file sua, ~35 file mat.
      - ban_hang.mdf 2 GB bi chen 1 MiB o giua, cat 1 MiB, ghi de 3 doan 64 KiB, noi them 4 MiB o cuoi.
        Chen/cat lam DICH toan bo du lieu phia sau, nhung FastCDC cat mau theo NOI DUNG nen chi vai mau
        quanh cho sua la moi -> chi gui len khoang 10-20 MiB thay vi 2 GB.
      - Cong chan bat thuong KHONG bao dong (ti le thay doi rat nho, noi dung moi la van ban binh thuong).
    Script khong dung toi file moi ~bks_canary*. Nhat ky ghi o <thu muc cha cua -Data>\logs\thay_doi_*.txt
    (nam NGOAI thu muc sao luu).
    An toan: tu choi chay neu thu muc khong co file moi ~bks_canary* (dau hieu la du lieu demo).
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File deploy\demo\thay_doi_du_lieu.ps1
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File deploy\demo\thay_doi_du_lieu.ps1 -Data D:\DemoBackup\DuLieu -Seed 8
#>
[CmdletBinding()]
param(
    [string]$Data = 'D:\DemoBackup\DuLieu',
    [int]$Seed = 0,              # 0 = ngau nhien moi lan; so khac 0 = lap lai dung cung thay doi
    [switch]$BoQuaMdf,           # khong dung toi file CSDL lon
    [switch]$Force
)
$ErrorActionPreference = 'Stop'
$sw = [Diagnostics.Stopwatch]::StartNew()
$utf8 = New-Object System.Text.UTF8Encoding $false
$MiB = 1MB

if (-not (Test-Path -LiteralPath $Data -PathType Container)) { Write-Host "Khong co thu muc $Data"; exit 1 }
$Data = (Resolve-Path -LiteralPath $Data).Path
if (-not (Get-ChildItem -LiteralPath $Data -Recurse -File -Filter '~bks_canary*') -and -not $Force) {
    Write-Host "Thu muc $Data khong co file moi ~bks_canary* -> khong giong du lieu demo. Dung -Force neu chac chan."
    exit 1
}
$rng = if ($Seed -ne 0) { New-Object System.Random $Seed } else { New-Object System.Random }
$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$log = New-Object System.Collections.Generic.List[string]
function Log($s) { Write-Host $s; $log.Add($s) }

Write-Host "== Quet $Data ..."
$all = @(Get-ChildItem -LiteralPath $Data -Recurse -File |
         Where-Object { $_.Name -notlike '~bks_canary*' -and $_.Extension.ToLower() -ne '.mdf' })
Log ("Truoc khi doi: {0:N0} file (khong tinh file moi va .mdf)" -f $all.Count)
$shuffled = @($all | Sort-Object { $rng.Next() })

# ------------------------------------------------------------------ noi dung van ban (entropy thap, khong trung nhau)
$words = 'hop dong', 'hoa don', 'khach hang', 'kho hang', 'doanh thu', 'cong no', 'nhap kho', 'xuat kho',
         'bao gia', 'luong', 'thue GTGT', 'chi phi', 'tam ung', 'thanh toan', 'du an', 'bao tri'
function New-TextContent([string]$ext, [int]$size, [string]$id) {
    $sb = New-Object System.Text.StringBuilder ($size + 256)
    $i = 0
    switch ($ext) {
        '.csv'  { [void]$sb.Append("ma,ngay,khach_hang,noi_dung,so_luong,don_gia,thanh_tien`r`n") }
        '.json' { [void]$sb.Append("[`r`n") }
        '.md'   { [void]$sb.Append("# Bao cao $id`r`n`r`n| STT | Noi dung | So tien |`r`n|---|---|---|`r`n") }
    }
    while ($sb.Length -lt $size) {
        $i++
        $w = $words[$rng.Next($words.Count)]
        $sl = $rng.Next(1, 500); $dg = $rng.Next(10, 99999) * 1000
        $day = '2026-{0:D2}-{1:D2}' -f $rng.Next(1, 13), $rng.Next(1, 29)
        switch ($ext) {
            '.csv'  { [void]$sb.AppendFormat("{0}-{1},{2},KH{3:D5},{4},{5},{6},{7}`r`n", $id, $i, $day, $rng.Next(99999), $w, $sl, $dg, $sl * $dg) }
            '.json' { [void]$sb.AppendFormat("  {{""id"": ""{0}-{1}"", ""ngay"": ""{2}"", ""loai"": ""{3}"", ""so_tien"": {4}}},`r`n", $id, $i, $day, $w, $sl * $dg) }
            '.md'   { [void]$sb.AppendFormat("| {0} | {1} ngay {2} | {3:N0} |`r`n", $i, $w, $day, $sl * $dg) }
            default { [void]$sb.AppendFormat("[{0}] {1} dong {2}: {3} - so luong {4}, don gia {5:N0} dong, ghi chu KH{6:D5}`r`n", $day, $id, $i, $w, $sl, $dg, $rng.Next(99999)) }
        }
    }
    if ($ext -eq '.json') { [void]$sb.Append("  {}`r`n]`r`n") }
    return $sb.ToString()
}

# ------------------------------------------------------------------ 1. THEM 70-100 file
$nThem = $rng.Next(70, 101)
$moi = Join-Path $Data "du_lieu_mau\moi_$stamp"
$sub = 'bao_cao', 'hop_dong', 'so_lieu'
$exts = '.txt', '.csv', '.json', '.md'
$addBytes = 0L
for ($k = 1; $k -le $nThem; $k++) {
    $dir = Join-Path $moi $sub[$k % $sub.Count]
    if (-not (Test-Path -LiteralPath $dir)) { [void](New-Item -ItemType Directory -Path $dir) }
    $ext = $exts[$rng.Next($exts.Count)]
    $size = $rng.Next(4, 257) * 1KB
    $path = Join-Path $dir ('tai_lieu_{0:D3}{1}' -f $k, $ext)
    [IO.File]::WriteAllText($path, (New-TextContent $ext $size "M$k"), $utf8)
    $addBytes += (Get-Item -LiteralPath $path).Length
}
Log ("[THEM] {0} file moi ({1:N1} MB) trong {2}" -f $nThem, ($addBytes / 1MB), $moi)

# ------------------------------------------------------------------ 2. XOA 30-40 file
$nXoa = $rng.Next(30, 41)
$xoa = @($shuffled | Select-Object -First $nXoa)
foreach ($f in $xoa) {
    Remove-Item -LiteralPath $f.FullName -Force
    $log.Add("   xoa  " + $f.FullName.Substring($Data.Length + 1))
}
Write-Host ("[XOA ] {0} file (danh sach trong nhat ky)" -f $nXoa)
$log.Insert($log.Count - $nXoa, ("[XOA ] {0} file:" -f $nXoa))

# ------------------------------------------------------------------ 3. SUA 10 file van ban
$editable = '.txt', '.csv', '.md', '.ini'
$sua = @($shuffled | Select-Object -Skip $nXoa | Where-Object { $editable -contains $_.Extension.ToLower() } | Select-Object -First 10)
Log ("[SUA ] {0} file:" -f $sua.Count)
foreach ($f in $sua) {
    $text = [IO.File]::ReadAllText($f.FullName)
    $note = if ($f.Extension.ToLower() -eq '.ini') { ';' } elseif ($f.Extension.ToLower() -eq '.csv') { '#' } else { '>>' }
    $lines = New-Object System.Collections.Generic.List[string]
    $lines.AddRange([string[]]($text -split "`r?`n"))
    $mid = [Math]::Max(1, [int]($lines.Count / 2))
    $lines.Insert($mid, "$note [SUA $stamp] chen them dong o giua file (dong $mid)")
    if ($lines.Count -gt 4) { $lines.RemoveAt(1) }                     # xoa 1 dong cu
    $lines.Add("$note [SUA $stamp] cap nhat cuoi ngay: so du {0:N0} dong" -f ($rng.Next(1, 99999) * 1000))
    [IO.File]::WriteAllText($f.FullName, ($lines -join "`r`n"), $utf8)
    Log ("   sua  {0}  ({1:N0} -> {2:N0} byte)" -f $f.FullName.Substring($Data.Length + 1), $f.Length, (Get-Item -LiteralPath $f.FullName).Length)
}

# ------------------------------------------------------------------ 4. CSDL 2 GB: them / sua / xoa noi dung
function New-Block([int]$size, [string]$tag) {
    $tpl = $utf8.GetBytes((New-TextContent '.txt' 65536 $tag))
    $b = New-Object byte[] $size
    for ($o = 0; $o -lt $size; $o += 65536) {
        [Buffer]::BlockCopy($tpl, 0, $b, $o, [Math]::Min(65536, $size - $o))
        $h = $utf8.GetBytes(('<<{0} khoi {1}>>' -f $tag, ($o / 65536)))
        [Buffer]::BlockCopy($h, 0, $b, $o, [Math]::Min($h.Length, $size - $o))
    }
    return , $b
}
function Copy-Bytes($src, $dst, [long]$count, [byte[]]$buf) {
    while ($count -gt 0) {
        $n = $src.Read($buf, 0, [int][Math]::Min([long]$buf.Length, $count))
        if ($n -le 0) { throw 'File CSDL ket thuc som' }
        $dst.Write($buf, 0, $n); $count -= $n
    }
}

$mdf = if ($BoQuaMdf) { $null } else { Get-ChildItem -LiteralPath $Data -Recurse -File -Filter '*.mdf' | Sort-Object Length -Descending | Select-Object -First 1 }
if ($mdf) {
    $L = [long]$mdf.Length
    $insAt = [long]([Math]::Floor($L * 0.30 / 4096) * 4096) + 1234       # le, khong trung bien mau cu
    $delAt = [long]([Math]::Floor($L * 0.70 / 4096) * 4096) + 777
    $insLen = 1 * $MiB; $delLen = 1 * $MiB; $appLen = 4 * $MiB
    $free = (New-Object IO.DriveInfo ([IO.Path]::GetPathRoot($mdf.FullName))).AvailableFreeSpace
    Log ("[CSDL] {0} ({1:N2} GB)" -f $mdf.FullName.Substring($Data.Length + 1), ($L / 1GB))
    $tmp = $mdf.FullName + '.dang_sua'
    if ($free -gt $L + 512MB) {
        Write-Host '       dang ghi lai file (chen + cat lam dich du lieu phia sau), 10-60 giay ...'
        $buf = New-Object byte[] (8 * $MiB)
        $src = [IO.File]::OpenRead($mdf.FullName)
        $dst = [IO.File]::Create($tmp)
        try {
            Copy-Bytes $src $dst $insAt $buf
            $blk = New-Block $insLen "CHEN-$stamp"; $dst.Write($blk, 0, $blk.Length)
            Copy-Bytes $src $dst ($delAt - $insAt) $buf
            [void]$src.Seek($delLen, 'Current')                                # bo qua 1 MiB = XOA
            Copy-Bytes $src $dst ($L - $delAt - $delLen) $buf
            $blk = New-Block $appLen "NOI-$stamp"; $dst.Write($blk, 0, $blk.Length)
        } finally { $src.Dispose(); $dst.Dispose() }
        Move-Item -LiteralPath $tmp -Destination $mdf.FullName -Force
        Log ("       THEM 1 MiB tai byte {0:N0} (moi byte phia sau dich +1 MiB)" -f $insAt)
        Log ("       XOA  1 MiB tai byte {0:N0} (goc) (moi byte phia sau dich -1 MiB)" -f $delAt)
    } else {
        Log ("       o dia con {0:N1} GB < can {1:N1} GB -> bo qua chen/cat, chi sua tai cho + noi them" -f ($free / 1GB), (($L + 512MB) / 1GB))
        $fs = [IO.File]::Open($mdf.FullName, 'Open', 'ReadWrite')
        try { [void]$fs.Seek(0, 'End'); $blk = New-Block $appLen "NOI-$stamp"; $fs.Write($blk, 0, $blk.Length) } finally { $fs.Dispose() }
    }
    Log ("       THEM 4 MiB vao cuoi file")
    $fs = [IO.File]::Open($mdf.FullName, 'Open', 'ReadWrite')
    try {
        $newLen = $fs.Length
        foreach ($p in 0.10, 0.50, 0.90) {
            $at = [long]([Math]::Floor($newLen * $p / 8192) * 8192)          # 1 "trang" SQL = 8 KiB
            $blk = New-Block (64 * 1KB) "SUA-$stamp"
            [void]$fs.Seek($at, 'Begin'); $fs.Write($blk, 0, $blk.Length)
            Log ("       SUA  64 KiB tai byte {0:N0} (ghi de tai cho)" -f $at)
        }
    } finally { $fs.Dispose() }
    Log ("       {0:N2} GB -> {1:N2} GB" -f ($L / 1GB), ($newLen / 1GB))
} elseif (-not $BoQuaMdf) { Log '[CSDL] khong tim thay file .mdf -> bo qua' }

# ------------------------------------------------------------------ tong ket + nhat ky
$logDir = Join-Path (Split-Path $Data -Parent) 'logs'
if (-not (Test-Path -LiteralPath $logDir)) { [void](New-Item -ItemType Directory -Path $logDir) }
$logFile = Join-Path $logDir "thay_doi_$stamp.txt"
$log.Insert(0, "Thay doi du lieu demo $stamp (Seed=$Seed) tren $Data")
[IO.File]::WriteAllLines($logFile, $log, $utf8)
Write-Host ''
Write-Host ("XONG trong {0:N1} giay: them {1}, xoa {2}, sua {3} file{4}." -f $sw.Elapsed.TotalSeconds, $nThem, $nXoa, $sua.Count,
            $(if ($mdf) { (' + CSDL {0:N2} GB (them/sua/xoa noi dung)' -f ($L / 1GB)) } else { '' }))
Write-Host "Nhat ky: $logFile"
Write-Host 'Bay gio bam "Sao luu ngay" tren web: chi gui len phan thay doi (vai chuc MB), khong phai 5 GB.'
