"""Quet thu muc cho v2, doc duoc duong dan dai hon 260 ky tu. FileCache cho dung lai danh sach mau cua file khong
doi."""
import os
import stat as _stat
from dataclasses import dataclass

from shared import config
from shared.snapshot import ExcludeMatcher, is_link, long_path, root_names, strip_long


@dataclass
class Entry:
    path: str  # "<ten goc>/con/file.txt", luon dung dau '/'
    type: str  # "file" hoac "dir"
    abs: str  # duong dan tuyet doi, khong kem tien to \\?\ o dau
    size: int
    mtime_ns: int
    attrs: int

    def to_tree(self, chunks=None):
        d = {"path": self.path, "type": self.type, "mtime_ns": self.mtime_ns, "attrs": self.attrs}
        if self.type == "file":
            d["size"] = self.size
            d["chunks"] = chunks if chunks is not None else []
        return d


def make_matcher(extra_patterns=()):
    """Bo loc mac dinh cua he thong cong them cac mau rieng, ap cho ca file lan thu muc."""
    m = ExcludeMatcher.from_config(config)
    for p in extra_patterns:
        m.dirs.append(p.lower())
        m.files.append(p.lower())
    return m


def _entry(rel, abs_path, st, typ):
    return Entry(rel, typ, strip_long(abs_path), st.st_size if typ == "file" else 0,
                 st.st_mtime_ns, getattr(st, "st_file_attributes", 0))


def scan(paths, matcher=None, on_error=None):
    """Sinh Entry theo thu tu co dinh: thu muc truoc noi dung cua no, ten da sap xep."""
    matcher = matcher or make_matcher()
    for base, name in zip(paths, root_names(paths)):
        lp = long_path(base)
        try:
            st = os.stat(lp)
        except OSError as e:
            if on_error:
                on_error(base, e)
            continue
        if matcher.skip_kho(base, name):
            continue
        if _stat.S_ISREG(st.st_mode):
            yield _entry(name, lp, st, "file")
            continue
        yield _entry(name, lp, st, "dir")
        stack = [(lp, name)]
        while stack:
            d, rel_d = stack.pop()
            try:
                with os.scandir(d) as it:
                    items = sorted(it, key=lambda e: e.name)
            except OSError as e:
                if on_error:
                    on_error(strip_long(d), e)
                continue
            if matcher.skip_kho(d, rel_d, items):
                continue
            subdirs = []
            for e in items:
                try:
                    if e.is_dir(follow_symlinks=False):
                        if not is_link(e) and not matcher.skip_dir(e.name, e.path, f"{rel_d}/{e.name}"):
                            subdirs.append(e)
                    elif e.is_file(follow_symlinks=False) and not matcher.skip_file(e.name, e.path):
                        yield _entry(f"{rel_d}/{e.name}", e.path, e.stat(follow_symlinks=False), "file")
                except OSError as err:
                    if on_error:
                        on_error(strip_long(e.path), err)
            # Thu muc thi yield ngay roi day vao stack theo chieu nguoc, de luc lay ra van dung thu tu ten.
            for e in subdirs:
                try:
                    yield _entry(f"{rel_d}/{e.name}", e.path, e.stat(follow_symlinks=False), "dir")
                except OSError as err:
                    if on_error:
                        on_error(strip_long(e.path), err)
            stack.extend((e.path, f"{rel_d}/{e.name}") for e in reversed(subdirs))


class FileCache:
    """{path: (size, mtime_ns, chunks)} cua snapshot truoc."""

    def __init__(self, tree=()):
        self._m = {e["path"]: e for e in tree if e.get("type") == "file"}

    @classmethod
    def from_snapshot(cls, snap):
        return cls(snap.get("tree", []) if snap else [])

    def __len__(self):
        return len(self._m)

    def match(self, entry):
        """Ban ghi cua snapshot truoc neu file khong doi (cung path, size, mtime_ns)."""
        e = self._m.get(entry.path)
        if e and e.get("size") == entry.size and e.get("mtime_ns") == entry.mtime_ns:
            return e
        return None
