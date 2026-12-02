"""File sharing (phone <-> laptop): safe listing, download path checks and streamed uploads into <share_dir>/From Phone/.

Never deletes, renames or overwrites anything that already exists. See docs/FILE_SHARING.md.
"""
from __future__ import annotations
import errno, os, re, shutil, stat, subprocess, sys, logging, threading, unicodedata
from pathlib import Path

log = logging.getLogger("ccc.files")
UPLOAD_SUBDIR = "From Phone"
MAX_NAME_BYTES = 200
GB = 1024 ** 3


class FileError(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg); self.status, self.msg = status, msg


def free_bytes(path) -> int:
    """Free space of the filesystem holding path (tests monkeypatch this)."""
    from .platform import get_platform
    return get_platform().free_space(path)


def share_root(settings) -> str:
    root = os.path.realpath(os.path.expanduser(settings.share_dir))
    if not os.path.isdir(root): raise FileError(404, "share folder does not exist")
    return root


def _hidden(name: str) -> bool:
    return name.startswith(".") or name.endswith(".part")


def _inside(root: str, p: str) -> bool:
    root, p = os.path.normcase(root), os.path.normcase(p)      # case-insensitive on Windows, identity elsewhere
    return p == root or p.startswith(root.rstrip(os.sep) + os.sep)


def _real_hidden(root: str, real: str) -> bool:
    """True if the resolved path has a hidden component below root (e.g. a visible symlink 'x' -> '.secret')."""
    rel = os.path.relpath(real, root)
    return rel != "." and any(_hidden(p) for p in rel.split(os.sep))


def resolve_rel(root: str, rel: str, allow_hidden: bool = False) -> str:
    """Resolve a root-relative path to a real path inside root, or raise FileError(400/404)."""
    if rel is None: rel = ""
    if "\x00" in rel or any(ord(c) < 32 for c in rel): raise FileError(400, "invalid path")
    if rel.startswith(("/", "\\")) or "\\" in rel: raise FileError(400, "invalid path")
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts): raise FileError(400, "invalid path")
    if _WINDOWS and any(_win_bad_component(p) for p in parts): raise FileError(404, "not found")
    if not allow_hidden and any(_hidden(p) for p in parts): raise FileError(404, "not found")
    real = os.path.realpath(os.path.join(root, *parts))
    if not _inside(root, real): raise FileError(404, "not found")
    if not allow_hidden and _real_hidden(root, real): raise FileError(404, "not found")
    return real


def list_dir(settings, rel: str) -> dict:
    root = share_root(settings)
    d = resolve_rel(root, rel)
    if not os.path.isdir(d): raise FileError(404, "not found")
    entries = []
    try:
        with os.scandir(d) as it:
            for e in it:
                if _hidden(e.name): continue
                try:
                    real = os.path.realpath(e.path)
                    if not _inside(root, real): continue  # symlink pointing outside the root
                    if _real_hidden(root, real): continue  # symlink to a hidden / .part entry
                    st = os.stat(real)
                except OSError:
                    continue
                if stat.S_ISDIR(st.st_mode): typ = "dir"
                elif stat.S_ISREG(st.st_mode): typ = "file"
                else: continue
                entries.append({"name": e.name, "type": typ, "size": st.st_size if typ == "file" else 0,
                                "mtime": int(st.st_mtime * 1000)})
    except OSError:
        raise FileError(404, "not found")
    entries.sort(key=lambda x: (-x["mtime"], x["name"]))
    relnorm = "/".join(p for p in rel.split("/") if p not in ("", "."))
    return {"root": os.path.basename(root) or "/", "path": relnorm, "free_bytes": free_bytes(root),
            "upload_max_bytes": int(settings.upload_max_gb * GB), "entries": entries}


def download_target(settings, rel: str) -> str:
    root = share_root(settings)
    real = resolve_rel(root, rel)
    try: st = os.stat(real)
    except OSError: raise FileError(404, "not found")
    if not stat.S_ISREG(st.st_mode): raise FileError(404, "not found")
    return real


_EDGE = re.compile(r"^[\s.]+|[\s.]+$")
FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_WIN_BAD = re.compile(r'[<>:"|?*]')
# device names stay devices with any extension and with spaces before it ("NUL .txt"); superscript digits count too
_WIN_RESERVED = re.compile(r"^(con|prn|aux|nul|conin\$|conout\$|com[0-9\u00b9\u00b2\u00b3]|lpt[0-9\u00b9\u00b2\u00b3])\s*(\..*)?$", re.I)
_WINDOWS = sys.platform.startswith("win")


def _dirfd_supported() -> bool:
    """True where uploads can use directory file descriptors (Linux, macOS). Windows has none: it takes the portable
    path (tests monkeypatch this to run the Windows code path on Linux)."""
    return bool(hasattr(os, "O_DIRECTORY") and hasattr(os, "O_NOFOLLOW") and os.open in os.supports_dir_fd
                and os.stat in os.supports_dir_fd and os.link in os.supports_dir_fd)


def _is_reparse(st) -> bool:
    """Symlink, junction or other reparse point (Windows: st_file_attributes; elsewhere: symlink)."""
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT)


def windows_safe_name(name: str) -> str:
    """Make a name valid on NTFS: no reserved characters / device names (CON, NUL, COM1 ...), no alternate-stream colon."""
    name = _EDGE.sub("", _WIN_BAD.sub("_", name))      # strip first: Windows drops trailing dots/spaces ("CON." is CON)
    if _WIN_RESERVED.match(name): name = "_" + name
    return name or "upload"


def _win_bad_component(p: str) -> bool:
    """Path parts Windows would alias to something else: alternate data streams / drive prefixes (':'), device names
    (CON, NUL, COM1 ...), and trailing dots/spaces (which Windows silently drops, so 'x.part.' would open 'x.part')."""
    return ":" in p or bool(_WIN_RESERVED.match(p)) or p != p.rstrip(". ") or bool(_WIN_BAD.search(p))


def _fd_real_path(fd: int, fallback: str) -> str:
    """Where a directory fd really points: /proc on Linux, F_GETPATH on macOS, else realpath of the path."""
    try: return os.readlink(f"/proc/self/fd/{fd}")
    except OSError: pass
    try:
        import fcntl
        if hasattr(fcntl, "F_GETPATH"):
            raw = fcntl.fcntl(fd, fcntl.F_GETPATH, b"\0" * 1024)
            return os.fsdecode(raw.split(b"\0", 1)[0])
    except (ImportError, OSError): pass
    return os.path.realpath(fallback)


def sanitize_name(name: str) -> str:
    name = unicodedata.normalize("NFC", (name or "").replace("\\", "/").split("/")[-1])
    # drop control/format chars (incl. RTL overrides, zero-width) and line/paragraph separators
    name = "".join(c for c in name if not unicodedata.category(c).startswith("C") and unicodedata.category(c) not in ("Zl", "Zp"))
    name = _EDGE.sub("", name)  # no leading dots (hidden), no leading/trailing spaces or dots (FAT/exFAT/Windows drop them)
    if name.lower().endswith(".part"): name = name[:-5] + "_part"
    if len(name.encode("utf-8")) > MAX_NAME_BYTES:
        stem, ext = os.path.splitext(name)
        if len(ext.encode("utf-8")) > 20: stem, ext = name, ""
        budget = MAX_NAME_BYTES - len(ext.encode("utf-8")) - 8  # room for " (NN)"
        stem = _EDGE.sub("", stem.encode("utf-8")[:budget].decode("utf-8", "ignore"))
        name = stem + ext if stem else ext.lstrip(".")
    return name or "upload"


def _candidates(name: str):
    yield name
    stem, ext = os.path.splitext(name)
    for n in range(1, 10000):
        yield f"{stem} ({n}){ext}"
    raise FileError(409, "too many files with this name")


class Upload:
    """One streamed upload. open() -> check_declared() -> write(chunk)* -> commit(); abort() is always safe (removes the .part).

    All file operations go through a directory fd for '<root>/From Phone' (checked once to be inside root), so swapping the
    folder for a symlink after the check cannot redirect writes. Concurrent uploads reserve their declared size so that
    together they cannot push free space below upload_min_free_gb.
    """
    _lock = threading.Lock()
    _outstanding: dict[int, int] = {}  # id(upload) -> declared bytes not yet written

    def __init__(self, settings, name: str):
        self.s = settings
        self.portable = not _dirfd_supported()
        self.name = sanitize_name(name)
        if self.portable or sys.platform.startswith("win"): self.name = windows_safe_name(self.name)
        self.max_bytes = int(settings.upload_max_gb * GB)
        self.min_free = int(settings.upload_min_free_gb * GB)
        self.fd = None; self.part = None; self.dir = None; self.dfd = None; self.written = 0; self.declared = None

    # ---- free-space reservation
    def _others(self) -> int:
        return sum(v for k, v in Upload._outstanding.items() if k != id(self))

    def _release(self):
        with Upload._lock: Upload._outstanding.pop(id(self), None)

    def check_declared(self, length: int | None):
        if length is None: return
        if length > self.max_bytes: raise FileError(413, "file is larger than the upload limit")
        with Upload._lock:
            if free_bytes(self.dir) - self._others() - length < self.min_free:
                raise FileError(507, "not enough free space on the laptop")
            self.declared = length
            Upload._outstanding[id(self)] = length

    def _exists(self, name: str) -> bool:
        if self.portable: return os.path.lexists(os.path.join(self.dir, name))
        try: os.stat(name, dir_fd=self.dfd, follow_symlinks=False); return True
        except FileNotFoundError: return False

    # ---- portable (Windows) helpers: no directory fds, so re-verify the folder before every create/commit
    def _verify_dir_portable(self, root: str):
        try: st = os.lstat(self.dir)
        except OSError: raise FileError(500, "cannot open the upload folder")
        if _is_reparse(st) or not stat.S_ISDIR(st.st_mode): raise FileError(403, "upload folder is not allowed")
        if not _inside(root, os.path.realpath(self.dir)): raise FileError(403, "upload folder is not allowed")

    def _open_portable(self, root: str, d: str):
        try: st = os.lstat(d)
        except FileNotFoundError:
            try: os.mkdir(d, 0o700)
            except FileExistsError: pass
            except OSError as e: raise FileError(500, f"cannot create the upload folder: {e.strerror}")
            st = os.lstat(d)
        except OSError as e: raise FileError(500, f"cannot open the upload folder: {e.strerror}")
        if _is_reparse(st): raise FileError(403, "upload folder is not allowed")      # symlink / junction / reparse point
        if not stat.S_ISDIR(st.st_mode): raise FileError(409, f"'{UPLOAD_SUBDIR}' exists and is not a folder")
        self.dir = os.path.realpath(d)
        if not _inside(root, self.dir): raise FileError(403, "upload folder is not allowed")
        if free_bytes(self.dir) < self.min_free: raise FileError(507, "not enough free space on the laptop")
        self._root = root
        for cand in _candidates(self.name):
            if self._exists(cand): continue
            part = cand + ".part"
            self._verify_dir_portable(root)
            try: self.fd = os.open(os.path.join(self.dir, part), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
                                   | getattr(os, "O_NOINHERIT", 0), 0o600)
            except FileExistsError: continue
            self.part = part
            return

    def open(self):
        root = share_root(self.s)
        d = os.path.join(root, UPLOAD_SUBDIR)
        if self.portable: return self._open_portable(root, d)
        try: os.mkdir(d, 0o700)
        except FileExistsError: pass
        except OSError as e: raise FileError(500, f"cannot create the upload folder: {e.strerror}")
        try: self.dfd = os.open(d, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        except NotADirectoryError: raise FileError(409, f"'{UPLOAD_SUBDIR}' exists and is not a folder")
        except OSError as e: raise FileError(500, f"cannot open the upload folder: {e.strerror}")
        real = _fd_real_path(self.dfd, d)  # where the fd really points (no TOCTOU)
        if not _inside(root, real): raise FileError(403, "upload folder is not allowed")
        self.dir = real
        if free_bytes(self.dir) < self.min_free: raise FileError(507, "not enough free space on the laptop")
        for cand in _candidates(self.name):
            if self._exists(cand): continue
            part = cand + ".part"
            try:
                self.fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600,
                                  dir_fd=self.dfd)
            except FileExistsError:
                continue
            self.part = part
            return

    def write(self, chunk: bytes):
        self.written += len(chunk)
        if self.written > self.max_bytes: raise FileError(413, "file is larger than the upload limit")
        with Upload._lock:
            if self.declared is not None:
                Upload._outstanding[id(self)] = max(0, self.declared - self.written)
            if free_bytes(self.dir) - self._others() - len(chunk) < self.min_free:
                raise FileError(507, "not enough free space on the laptop")
        mv = memoryview(chunk)
        while mv:
            n = os.write(self.fd, mv); mv = mv[n:]

    def _place(self, final: str, use_link: bool) -> None:
        """Put the .part at `final` without ever replacing an existing file. Raises FileExistsError if taken."""
        if self.portable:
            self._verify_dir_portable(self._root)
            src, dst = os.path.join(self.dir, self.part), os.path.join(self.dir, final)
            if use_link:   # NTFS: link() fails with FileExistsError when taken
                os.link(src, dst); os.unlink(src)
            else:          # claim the name exclusively, then replace our own empty placeholder
                os.close(os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600))
                os.replace(src, dst)
            return
        if use_link:  # atomic no-replace: link() fails with EEXIST
            os.link(self.part, final, src_dir_fd=self.dfd, dst_dir_fd=self.dfd, follow_symlinks=False)
            os.unlink(self.part, dir_fd=self.dfd)
        else:  # filesystems without hard links (exFAT/FAT, some FUSE): claim the name with O_EXCL, then replace our own placeholder
            os.close(os.open(final, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600,
                             dir_fd=self.dfd))
            os.replace(self.part, final, src_dir_fd=self.dfd, dst_dir_fd=self.dfd)

    def commit(self) -> tuple[str, int]:
        os.close(self.fd); self.fd = None
        use_link = True
        for cand in _candidates(self.name):
            try:
                self._place(cand, use_link)
            except FileExistsError:
                continue
            except OSError as e:
                if use_link and (self.portable or e.errno in (errno.EPERM, errno.EOPNOTSUPP, errno.ENOTSUP, errno.EMLINK, errno.ENOSYS)):
                    use_link = False
                    try: self._place(cand, False)
                    except FileExistsError: continue
                else:
                    raise
            self.part = None
            self._close_dir(); self._release()
            return cand, self.written

    def _close_dir(self):
        if self.dfd is not None:
            try: os.close(self.dfd)
            except OSError: pass
            self.dfd = None

    def abort(self):
        if self.fd is not None:
            try: os.close(self.fd)
            except OSError: pass
            self.fd = None
        if self.part and self.portable and self.dir:
            try: os.unlink(os.path.join(self.dir, self.part))
            except OSError: pass
        elif self.part and self.dfd is not None:
            try: os.unlink(self.part, dir_fd=self.dfd)
            except OSError: pass
        self.part = None
        self._close_dir(); self._release()


def notify_received(name: str) -> None:
    """Best-effort desktop notification (platform layer: argument lists, no shell).

    The phone-chosen name goes in the body; the platform escapes it where the body is markup (Linux notify-send) and
    passes it as plain text elsewhere (Windows toast XML-escapes it, macOS gets it as an argv item)."""
    log.info("received %r from phone", name)
    from .platform import get_platform
    get_platform().notify("Received from phone", name)
