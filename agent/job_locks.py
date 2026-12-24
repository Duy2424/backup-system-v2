"""
Cho duy nhat cac viec chay cung luc tren mot may phai cho nhau:

  - cung doc hoac doi cau hinh Windows
  - cung ghi vao mot thu muc
  - thay ban sao cu trong khi viec khac dang doc no de khoi phuc
  - cung lam viec voi mot router
  - cung tao anh he dieu hanh, Windows moi luc chi lam mot anh

Con lai thi chay song song. Khoa chi co trong tien trinh agent, agent tat la het.
"""
import contextlib
import os
import threading
import time

from shared.snapshot import strip_long

_cond = threading.Condition()
_held = []  # [(loai, ten)] cac khoa dang co viec giu
_SYSTEM, _WRITE, _CONTENT, _ROUTER, _IMAGE = "cau hinh Windows", "ghi", "noi dung", "router", "anh"
FILE_WAITS = (2, 5, 10, 20)  # giay, nghi giua cac lan ghi lai file dang bi viec khac doc


def _key(path):
    """Duong dan that (theo junction, o subst), hai cach viet cung mot thu muc ra mot khoa."""
    return os.path.normcase(strip_long(os.path.realpath(strip_long(path)))).rstrip("\\/")


def _clash(a, b):
    """Trung nhau, hoac cai nay nam trong cai kia."""
    return a[0] == b[0] and (a[1] == b[1] or a[1].startswith(b[1] + os.sep) or b[1].startswith(a[1] + os.sep))


def _take(mine, seconds):
    with _cond:
        # Lay du moi khoa cung luc hoac khong lay gi, nen hai viec khong the cho vong nhau
        if not _cond.wait_for(lambda: not any(_clash(m, h) for m in mine for h in _held), seconds):
            return False
        _held.extend(mine)
        return True


def _give_back(mine):
    with _cond:
        for m in mine:
            _held.remove(m)
        _cond.notify_all()


@contextlib.contextmanager
def _hold(mine, rep, message, at=1):
    """at: so phan tram bao len app trong luc cho."""
    if not _take(mine, 0):
        while True:
            if rep:
                rep(at, message)  # nem JobCancelled neu nguoi dung huy luc dang cho
            if _take(mine, 1):
                break
    try:
        yield
    finally:
        _give_back(mine)


def system(rep=None, at=1):
    """Doc hoac doi cau hinh Windows. Khong xen vao giua, neu khong ban sao luu ghi phai cau hinh moi ap mot nua."""
    return _hold([(_SYSTEM, "")], rep, "Đang chờ tác vụ khác đọc hoặc đổi cấu hình Windows xong…", at)


@contextlib.contextmanager
def try_system():
    """Nhu system nhung khong cho: tra ve False neu dang co viec giu."""
    mine = [(_SYSTEM, "")]
    if not _take(mine, 0):
        yield False
        return
    try:
        yield True
    finally:
        _give_back(mine)


def router(host, rep=None):
    """Hai viec dung chung ten file tam tren router nen phai lan luot."""
    return _hold([(_ROUTER, host.lower())], rep, f"Đang chờ tác vụ khác làm xong với router {host}…")


def image(rep=None):
    return _hold([(_IMAGE, "")], rep, "Đang chờ tác vụ khác tạo ảnh hệ điều hành xong…")


def writing(paths, rep=None, reading=()):
    """Ghi vao cac thu muc nay. reading: ban sao luu dang doc de khoi phuc, chua cho viec khac thay no."""
    first = next(iter(paths), "")
    return _hold([(_WRITE, _key(p)) for p in paths] + [(_CONTENT, _key(p)) for p in reading], rep,
                 f"Đang chờ tác vụ khác ghi xong vào {first}…")


def swapping(path, rep=None, at=1):
    """Thay ban sao cu bang ban moi. Cho cac viec dang khoi phuc tu ban cu doc xong."""
    return _hold([(_CONTENT, _key(path))], rep, f"Đang chờ tác vụ khôi phục đọc xong {path}…", at)


def others_writing(folder, mine):
    """Co viec khac trong agent nay dang ghi vao trong folder khong, ngoai cac dich `mine`."""
    here, mine = (_WRITE, _key(folder)), {(_WRITE, _key(p)) for p in mine}
    with _cond:
        return any(_clash(here, h) and h not in mine for h in _held)


def restore_past_locks(run, others, rep=None):
    """run() khoi phuc tai cho, tra ve dict co errors_count va delete_errors.

    Viec sao luu dang doc file nao thi Windows khong cho thay file do. Con viec khac dang chay (others()) thi nghi mot
    nhip roi lam lai: lan sau file da dung duoc bo qua, chi lam phan con thieu."""
    r = run()
    for secs in FILE_WAITS:
        n = r.get("errors_count", 0) + len(r.get("delete_errors") or [])
        if not n or not others():
            break
        for left in range(secs, 0, -1):
            if rep:
                rep(95, f"Còn {n} file đang bị giữ, có thể do tác vụ khác đang đọc. Thử lại sau {left} giây…")
            time.sleep(1)
        again = run()
        r = {**r, "errors": again.get("errors") or [], "errors_count": again.get("errors_count", 0),
             "delete_errors": again.get("delete_errors") or [],
             "deleted": r.get("deleted", 0) + again.get("deleted", 0)}
    return r
