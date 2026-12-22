"""
Ban sao bat bien len cloud S3 (Object Lock) - chay tren S3 gia lap (moto), khong can mang.
Kiem: cau hinh + niem phong secret, tao bucket co Object Lock, day chi-them (snapshot sau cung), bo qua file da co,
kiem tra thieu file, thu xoa ban dang khoa bi tu choi, dung lai kho tu cloud kiem SHA-256, lich hang ngay, API quyen admin.
"""
import base64
import hashlib
import time
from datetime import datetime

import pytest
import requests

from shared import config, database
from tests.core_helpers import SMALL, file_hashes, new_repo, reopen, write

moto = pytest.importorskip("moto")
from moto import mock_aws  # noqa: E402

from server import cloud  # noqa: E402

SECRET = "test-secret"
BUCKET = "kho-bat-bien"


@pytest.fixture()
def s3(env, tmp_path, monkeypatch):
    for k, v in {"AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing", "AWS_DEFAULT_REGION": "us-east-1",
                 "AWS_SECURITY_TOKEN": "testing", "AWS_SESSION_TOKEN": "testing"}.items():
        monkeypatch.setenv(k, v)
    kho = tmp_path / "kho"
    repo = new_repo(kho, SMALL, 256 * 1024)
    src = tmp_path / "DuLieu"
    write(src / "hop_dong.docx", "Hợp đồng số 01".encode() * 3000)
    write(src / "sub" / "anh.bin", bytes(range(256)) * 2000)
    repo.backup([str(src)])
    monkeypatch.setattr(config, "KHO_DIR", str(kho))
    monkeypatch.setattr(config, "KHO_URL", "")
    with mock_aws():
        cloud.save_settings({"bucket": BUCKET, "access_key": "AKIATEST", "secret_key": "bi-mat-123",
                             "prefix": "kho", "lock_mode": "COMPLIANCE", "retention_days": 7, "workers": 3}, SECRET)
        cloud._set(running=False)

        class S:
            pass
        o = S()
        o.env, o.kho, o.src, o.repo, o.tmp = env, kho, src, repo, tmp_path
        o.cli = cloud._client(cloud.load_settings(), SECRET)
        yield o


def _keys(cli, prefix="kho/"):
    r = cli.list_objects_v2(Bucket=BUCKET, Prefix=prefix)
    return sorted(o["Key"] for o in r.get("Contents") or [])


def _kho_files(kho):
    out = {"config"} | {f"keys/{p.name}" for p in (kho / "keys").iterdir()}
    out |= {f"packs/{p.name[:2]}/{p.name}" for p in (kho / "packs").rglob("*") if p.is_file()}
    out |= {f"snapshots/{p.name}" for p in (kho / "snapshots").iterdir()}
    return out


def test_settings_validation_and_sealed_secret(env):
    with pytest.raises(cloud.CloudError, match="bucket"):
        cloud.save_settings({"bucket": "Ten_Sai!"}, SECRET)
    with pytest.raises(cloud.CloudError, match="Endpoint"):
        cloud.save_settings({"endpoint": "ftp://x"}, SECRET)
    with pytest.raises(cloud.CloudError, match="1 đến 3650"):
        cloud.save_settings({"retention_days": 0}, SECRET)
    with pytest.raises(cloud.CloudError, match="Cần bucket"):
        cloud.save_settings({"enabled": True}, SECRET)
    st = cloud.save_settings({"bucket": "b-ok", "access_key": "AK", "secret_key": "bi-mat-that",
                              "endpoint": "http://100.101.102.103:9000"}, SECRET)
    assert st["configured"] and st["settings"]["has_secret"]
    assert "bi-mat-that" not in str(st)  # khong bao gio tra secret ra ngoai
    sealed = database.get_setting("cloud_secret")
    assert sealed.startswith("v1:") and "bi-mat-that" not in sealed
    assert cloud._unseal(sealed, SECRET) == "bi-mat-that"
    with pytest.raises(cloud.CloudError) as e:
        cloud._unseal(sealed, "khoa-server-khac")
    assert e.value.code == "secret_lost"
    # luu lai form khong nhap secret -> giu secret cu
    cloud.save_settings({"bucket": "b-ok", "secret_key": ""}, SECRET)
    assert database.get_setting("cloud_secret") == sealed


def test_object_lock_bucket_append_only_push_skips_existing(s3, monkeypatch):
    t = cloud.create_bucket(SECRET)
    assert t["ok"] and t["object_lock"]["enabled"] and t["versioning"] == "Enabled"
    with pytest.raises(cloud.CloudError) as e:
        cloud.create_bucket(SECRET)
    assert e.value.code == "exists"

    order = []
    real_put = cloud._put
    monkeypatch.setattr(cloud, "_put", lambda cli, s, rel, data: (order.append(rel), real_put(cli, s, rel, data))[1])
    r = cloud.sync(SECRET, by="test")
    assert r["status"] == "ok", r
    local = _kho_files(s3.kho)
    assert {k[len("kho/"):] for k in _keys(s3.cli)} == local
    assert r["uploaded"] == len(local) and r["skipped"] == 0
    # snapshot chi len sau khi moi pack / key / config da len
    first_snap = min(i for i, rel in enumerate(order) if rel.startswith("snapshots/"))
    assert all(not rel.startswith("snapshots/") for rel in order[:first_snap])
    assert all(rel.startswith("snapshots/") for rel in order[first_snap:])
    # moi file deu bi khoa COMPLIANCE
    for k in _keys(s3.cli):
        h = s3.cli.head_object(Bucket=BUCKET, Key=k)
        assert h["ObjectLockMode"] == "COMPLIANCE" and (h["ObjectLockRetainUntilDate"] - datetime.now(h[
            "ObjectLockRetainUntilDate"].tzinfo)).days >= 6
    # chay lai: khong day gi
    r2 = cloud.sync(SECRET)
    assert r2["status"] == "ok" and r2["uploaded"] == 0 and r2["skipped"] == len(local)
    # sao luu them -> chi day phan moi
    write(s3.src / "moi.txt", b"du lieu moi " * 5000)
    s3.repo.backup([str(s3.src)])
    r3 = cloud.sync(SECRET)
    assert r3["status"] == "ok" and 0 < r3["uploaded"] < len(_kho_files(s3.kho))
    assert {k[len("kho/"):] for k in _keys(s3.cli)} == _kho_files(s3.kho)
    assert cloud.state()["last_sync"]["uploaded"] == r3["uploaded"]
    assert cloud.summary()["last"]["status"] == "ok"


def test_verify_reports_missing_files(s3):
    cloud.create_bucket(SECRET)
    assert cloud.sync(SECRET)["status"] == "ok"
    v = cloud.verify(SECRET)
    assert v["status"] == "ok" and v["missing_count"] == 0 and v["retention_sample"]["mode"] == "COMPLIANCE"
    write(s3.src / "sau_khi_day.txt", b"chua len cloud " * 4000)
    s3.repo.backup([str(s3.src)])
    v2 = cloud.verify(SECRET)
    assert v2["status"] == "error" and v2["missing_count"] >= 2  # it nhat 1 pack + 1 snapshot moi
    assert any(m.startswith("snapshots/") for m in v2["missing"])


def test_deleting_locked_version_is_refused(s3):
    cloud.create_bucket(SECRET)
    r = cloud.test_delete(SECRET)
    assert r["ok"], r
    assert r["survived"] and all(a["denied"] for a in r["attempts"])
    # bucket khong bat Object Lock -> bai thu phai bao KHONG an toan
    s3.cli.create_bucket(Bucket="khong-khoa")
    cloud.save_settings({"bucket": "khong-khoa"}, SECRET)
    t = cloud.test_connection(None, SECRET)
    assert not t["object_lock"]["enabled"] and any("KHÔNG bật Object Lock" in w for w in t["warnings"])
    with pytest.raises(cloud.CloudError) as e:
        cloud.test_delete(SECRET)
    assert e.value.code == "probe_failed"


def test_rebuild_repo_from_cloud_checks_sha256(s3):
    cloud.create_bucket(SECRET)
    assert cloud.sync(SECRET)["status"] == "ok"
    dr = s3.tmp / "kho-tu-cloud"
    r = cloud.restore(SECRET, str(dr))
    assert r["status"] == "ok" and r["bad_count"] == 0, r
    assert file_hashes(dr) == file_hashes(s3.kho)
    # kho dung lai mo duoc va khoi phuc dung du lieu
    repo = reopen(dr)
    sid = repo.backend.list_snapshots()[0]
    sid = sid["id"] if isinstance(sid, dict) else sid
    out = s3.tmp / "out"
    repo.restore(sid, str(out))
    assert file_hashes(out / "DuLieu") == file_hashes(s3.src)
    # 1 file tren cloud bi tran (ten la SHA-256 nhung noi dung khac) -> khong ghi, bao loi
    fake_id = "ab" + "0" * 62
    body = b"ransomware"
    s3.cli.put_object(Bucket=BUCKET, Key=f"kho/packs/ab/{fake_id}", Body=body,
                      ContentMD5=base64.b64encode(hashlib.md5(body).digest()).decode())  # noqa: S324
    dr2 = s3.tmp / "kho-tu-cloud-2"
    r2 = cloud.restore(SECRET, str(dr2))
    assert r2["status"] == "error" and r2["bad"] == [f"packs/ab/{fake_id}"]
    assert not (dr2 / "packs" / "ab" / fake_id).exists()
    # dich khong hop le
    with pytest.raises(cloud.CloudError, match="đầy đủ"):
        cloud.start_restore(SECRET, "tuong-doi")
    with pytest.raises(cloud.CloudError, match="đang chạy"):
        cloud.start_restore(SECRET, str(s3.kho / "con"))


def test_damaged_local_pack_is_not_pushed(s3):
    """Pack hong tren dia ma day len cloud co khoa thi ban hong nam do toi het han giu, khong sua duoc: phai chan va noi
    ro file nao; snapshot (danh muc) cung khong duoc len khi con thieu pack."""
    cloud.create_bucket(SECRET)
    pack = next(p for p in (s3.kho / "packs").rglob("*") if p.is_file())
    pack.chmod(0o600)
    data = bytearray(pack.read_bytes())
    data[len(data) // 2] ^= 0xFF
    pack.write_bytes(data)
    r = cloud.sync(SECRET)
    assert r["status"] == "error" and any(pack.name in e and "hỏng" in e for e in r["errors"]), r
    assert not any(pack.name in k or "/snapshots/" in k for k in _keys(s3.cli))


def test_rebuild_refuses_a_folder_that_holds_another_repo(s3):
    """Chon nham thu muc dang chua kho khac: khong duoc tron pack cua 2 kho (khac khoa, khong doc duoc nua)."""
    cloud.create_bucket(SECRET)
    assert cloud.sync(SECRET)["status"] == "ok"
    other = s3.tmp / "kho-khac"
    new_repo(other)
    before = file_hashes(other)
    r = cloud.restore(SECRET, str(other))
    assert r["status"] == "error" and "kho KHÁC" in r["message"], r
    assert file_hashes(other) == before


def test_daily_schedule_runs_once_per_day(s3, monkeypatch):
    cloud.create_bucket(SECRET)
    started = []
    monkeypatch.setattr(cloud, "sync", lambda secret, by: (started.append(by), cloud._set(running=False)))
    cloud.save_settings({"enabled": True, "time": "02:30"}, SECRET)
    assert not cloud.tick(SECRET, datetime(2026, 12, 17, 2, 0))
    assert cloud.tick(SECRET, datetime(2026, 12, 17, 2, 31))
    time.sleep(0.2)
    assert not cloud.tick(SECRET, datetime(2026, 12, 17, 9, 0))  # hom nay da chay
    assert cloud.tick(SECRET, datetime(2026, 12, 18, 3, 0))
    time.sleep(0.2)
    assert started == ["lịch", "lịch"]


def test_cloud_api_admin_only_and_never_leaks_secret(s3):
    env = s3.env
    s = requests.Session()
    s.headers["X-CSRF-Token"] = s.post(f"{env.url}/api/ui/login",
                                       json={"username": "admin", "password": "admin-pass-123"}).json()["csrf"]
    d = s.get(f"{env.url}/api/ui/cloud").json()
    assert d["configured"] and "bi-mat-123" not in str(d) and "secret_sealed" not in d["settings"]
    assert s.post(f"{env.url}/api/ui/cloud/create-bucket").json()["object_lock"]["enabled"]
    assert s.post(f"{env.url}/api/ui/cloud/sync").status_code == 202
    deadline = time.time() + 30
    while time.time() < deadline and s.get(f"{env.url}/api/ui/cloud").json()["status"]["running"]:
        time.sleep(0.1)
    st = s.get(f"{env.url}/api/ui/cloud").json()
    assert st["last_sync"]["status"] == "ok" and st["last_sync"]["by"] == "admin"
    assert s.post(f"{env.url}/api/ui/cloud", json={"bucket": "SAI TEN"}).status_code == 400
    database.create_user("nhanvien", "mat-khau-123", "user")
    u = requests.Session()
    u.headers["X-CSRF-Token"] = u.post(f"{env.url}/api/ui/login",
                                       json={"username": "nhanvien", "password": "mat-khau-123"}).json()["csrf"]
    assert u.get(f"{env.url}/api/ui/cloud").status_code == 403
    assert u.post(f"{env.url}/api/ui/cloud/sync").status_code == 403


def test_rebuild_never_writes_outside_target_dir(s3):
    """Bucket bi chiem / dung chung: ten object co '..' hoac '\' khong duoc ghi file ra ngoai thu muc dich."""
    cloud.create_bucket(SECRET)
    assert cloud.sync(SECRET)["status"] == "ok"
    body = b"echo pwned"
    md5 = base64.b64encode(hashlib.md5(body).digest()).decode()  # noqa: S324
    evil = ["keys/../../thoat.txt", r"snapshots/..\..\thoat2.txt", "packs/../../../thoat3.txt",
            "keys/" + hashlib.sha256(body).hexdigest() + "/../../thoat4.txt", "packs/zz/" + "1" * 64]
    for rel in evil:
        s3.cli.put_object(Bucket=BUCKET, Key=f"kho/{rel}", Body=body, ContentMD5=md5)
    dr = s3.tmp / "a" / "b" / "kho-tu-cloud"
    r = cloud.restore(SECRET, str(dr))
    escaped = [p for p in s3.tmp.rglob("thoat*")]
    assert not escaped, escaped
    assert r["status"] == "error" and sorted(r["bad"]) == sorted(evil), r
    assert not (dr / "packs" / "zz").exists()
    assert file_hashes(dr) == file_hashes(s3.kho)  # phan hop le van ve du


def test_push_message_uses_readable_size_units(s3):
    """Truoc day dung luong luon doi ra MB: lan day vai KB hien "(0,0 MB)" - tuong nhu khong day gi."""
    cloud.create_bucket(SECRET)
    r = cloud.sync(SECRET, by="test")
    assert r["status"] == "ok" and r["uploaded"] > 0, r
    assert "0,0 MB" not in r["message"] and " KB)" in r["message"], r["message"]
