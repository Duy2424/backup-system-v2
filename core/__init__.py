"""
Kho v2: chia mau FastCDC, khu trung lap, ma hoa AES-256-GCM, kho chi cho them.

  scanner     duyet thu muc, dung lai ket qua cua file khong doi
  chunker     cat mau FastCDC
  crypto      khoa (scrypt), chunk ID HMAC-SHA256, ma hoa AES-GCM
  packer      gom mau thanh pack
  repo_local  kho tren thu muc; repo_http: kho qua API
  repository  init / backup / restore / snapshots / check
  cli         python -m core ...
"""
FORMAT_VERSION = 1
