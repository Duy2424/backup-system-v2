"""
Kho v2: cat mau bang FastCDC, khu trung lap, ma hoa AES-256-GCM. Kho chi cho them, khong xoa.

  scanner     duyet thu muc, nho file khong doi de khoi doc lai
  chunker     cat mau FastCDC
  crypto      khoa (scrypt), ID cua mau (HMAC-SHA256), ma hoa AES-GCM
  packer      gom mau thanh pack
  repo_local  kho tren thu muc; repo_http la kho qua API
  repository  init, backup, restore, snapshots, check
  cli         python -m core ...
"""
FORMAT_VERSION = 1
