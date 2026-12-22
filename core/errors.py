"""Cac loai loi cua core."""


class CoreError(Exception):
    """Goc cua moi loi trong core."""


class IntegrityError(CoreError):
    """Du lieu khong xac thuc duoc (bi sua, hong, cat bot) hoac sai khoa. Khong duoc dung du lieu nay."""


class WrongPassword(CoreError):
    """Mat khau khong mo duoc key file nao cua kho."""


class RepoError(CoreError):
    """Kho khong hop le, sai phien ban, hoac thao tac khong duoc phep."""


class NotFound(RepoError):
    """Khong co pack, snapshot, key hoac config can tim."""


class Cancelled(CoreError):
    """Nguoi dung huy giua chung."""
