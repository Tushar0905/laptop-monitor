"""Upload through the portable (Windows) code path: no directory fds. Runs on any OS by forcing files._dirfd_supported() to
False; Windows-only facts (reparse-point attribute, reserved names) are simulated. Real NTFS runs: CI windows runner."""
import os, stat, sys
import pytest
from ccc import files as F
from conftest import Env


@pytest.fixture
def portable(monkeypatch):
    monkeypatch.setattr(F, "_dirfd_supported", lambda: False)


def setup(tmp_path, **over):
    env = Env(tmp_path, **over)
    share = tmp_path / "share"; share.mkdir()
    env.settings.share_dir = str(share); env.settings.upload_min_free_gb = 0
    return env.settings, share


def do_upload(s, name, data=b"hello"):
    u = F.Upload(s, name); u.open(); u.check_declared(len(data)); u.write(data)
    return u.commit()


def test_portable_happy_path_and_no_overwrite(tmp_path, portable):
    s, share = setup(tmp_path)
    u = F.Upload(s, "a.txt"); assert u.portable
    assert do_upload(s, "a.txt", b"one") == ("a.txt", 3)
    assert do_upload(s, "a.txt", b"two")[0] == "a (1).txt"
    d = share / "From Phone"
    assert (d / "a.txt").read_bytes() == b"one" and (d / "a (1).txt").read_bytes() == b"two" and not list(d.glob("*.part"))


def test_portable_exclusive_placeholder_when_hardlinks_unsupported(tmp_path, portable, monkeypatch):
    s, share = setup(tmp_path)
    def nolink(*a, **k): raise OSError(1, "no hard links on this filesystem")
    monkeypatch.setattr(F.os, "link", nolink)
    assert do_upload(s, "b.bin", b"xyz")[0] == "b.bin"
    assert do_upload(s, "b.bin", b"abc")[0] == "b (1).bin"
    assert (share / "From Phone" / "b.bin").read_bytes() == b"xyz"


def test_portable_race_never_replaces_existing(tmp_path, portable):
    s, share = setup(tmp_path)
    u = F.Upload(s, "c.txt"); u.open(); u.write(b"mine")
    (share / "From Phone" / "c.txt").write_text("theirs")           # appears between open() and commit()
    assert u.commit()[0] == "c (1).txt"
    assert (share / "From Phone" / "c.txt").read_text() == "theirs"


def test_portable_upload_folder_symlink_is_refused(tmp_path, portable):
    if not hasattr(os, "symlink"): pytest.skip("no symlinks")
    s, share = setup(tmp_path)
    outside = tmp_path / "outside"; outside.mkdir()
    os.symlink(outside, share / "From Phone")
    with pytest.raises(F.FileError) as e: F.Upload(s, "x.txt").open()
    assert e.value.status == 403 and not list(outside.iterdir())


def test_portable_upload_folder_reparse_point_is_refused(tmp_path, portable, monkeypatch):
    """A Windows junction looks like a plain directory to os.lstat except for FILE_ATTRIBUTE_REPARSE_POINT."""
    s, share = setup(tmp_path)
    (share / "From Phone").mkdir()
    real = os.lstat
    class St:
        def __init__(self, st): self._s = st; self.st_file_attributes = F.FILE_ATTRIBUTE_REPARSE_POINT
        def __getattr__(self, k): return getattr(self._s, k)
    monkeypatch.setattr(F.os, "lstat", lambda p, *a, **k: St(real(p, *a, **k)) if str(p).endswith("From Phone") else real(p, *a, **k))
    with pytest.raises(F.FileError) as e: F.Upload(s, "x.txt").open()
    assert e.value.status == 403


def test_portable_folder_swapped_to_junction_midway_is_caught_at_commit(tmp_path, portable, monkeypatch):
    s, share = setup(tmp_path)
    u = F.Upload(s, "z.txt"); u.open(); u.write(b"data")
    real = os.lstat
    class St:
        def __init__(self, st): self._s = st; self.st_file_attributes = F.FILE_ATTRIBUTE_REPARSE_POINT
        def __getattr__(self, k): return getattr(self._s, k)
    monkeypatch.setattr(F.os, "lstat", lambda p, *a, **k: St(real(p, *a, **k)) if str(p).endswith("From Phone") else real(p, *a, **k))
    with pytest.raises(F.FileError): u.commit()
    monkeypatch.undo()
    u.abort()
    assert not list((share / "From Phone").iterdir())


def test_portable_folder_is_a_file(tmp_path, portable):
    s, share = setup(tmp_path); (share / "From Phone").write_text("x")
    with pytest.raises(F.FileError) as e: F.Upload(s, "x").open()
    assert e.value.status == 409


def test_portable_abort_removes_part(tmp_path, portable):
    s, share = setup(tmp_path)
    u = F.Upload(s, "q.txt"); u.open(); u.write(b"x"); assert list((share / "From Phone").glob("*.part"))
    u.abort(); assert not list((share / "From Phone").iterdir())


@pytest.mark.parametrize("raw,expect", [("CON", "_CON"), ("nul.txt", "_nul.txt"), ("COM1.log", "_COM1.log"), ("a:b.txt", "a_b.txt"),
                                        ("what?.txt", "what_.txt"), ("report.txt", "report.txt"), ("console.txt", "console.txt"),
                                        ("file.txt:hidden", "file.txt_hidden")])
def test_windows_safe_names(raw, expect):
    assert F.windows_safe_name(raw) == expect


def test_portable_upload_applies_windows_names(tmp_path, portable):
    s, share = setup(tmp_path)
    assert do_upload(s, "aux.txt")[0] == "_aux.txt"


def test_reparse_attribute_detection():
    class S: st_mode = stat.S_IFDIR; st_file_attributes = 0x410
    class P: st_mode = stat.S_IFDIR
    assert F._is_reparse(S) and not F._is_reparse(P)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux dir-fd path")
def test_dirfd_path_still_used_on_linux(tmp_path):
    s, share = setup(tmp_path)
    assert F._dirfd_supported() is True and F.Upload(s, "a").portable is False
    assert do_upload(s, "a.txt")[0] == "a.txt"


def test_fd_real_path_fallbacks(tmp_path):
    fd = os.open(tmp_path, os.O_RDONLY)
    try: assert os.path.realpath(F._fd_real_path(fd, str(tmp_path))) == os.path.realpath(tmp_path)
    finally: os.close(fd)
    assert F._fd_real_path(10 ** 6, str(tmp_path)) == os.path.realpath(tmp_path)      # bad fd -> realpath fallback (macOS without F_GETPATH)


def test_inside_uses_normcase(monkeypatch):
    monkeypatch.setattr(F.os.path, "normcase", lambda p: p.lower())
    assert F._inside("/Share", "/share/x") and not F._inside("/Share", "/shared/x")


@pytest.mark.parametrize("raw,expect", [("CON .txt", "_CON .txt"), ("CON.", "_CON"), ("nul.tar.gz", "_nul.tar.gz"),
                                        ("COM¹.txt", "_COM¹.txt"), ("CONIN$", "_CONIN$"), ("conout$.log", "_conout$.log"),
                                        ("LPT²", "_LPT²"), ("comet.txt", "comet.txt"), ("a.txt::$DATA", "a.txt__$DATA")])
def test_windows_safe_names_device_aliases(raw, expect):
    assert F.windows_safe_name(raw) == expect


@pytest.mark.parametrize("rel", ["a.txt:secret", "a.txt::$DATA", "C:x", "CON", "sub/nul.txt", "COM1", "x.part.", "x.part ",
                                 "sub./a", "what?.txt", "a<b"])
def test_resolve_rel_rejects_windows_aliases(tmp_path, monkeypatch, rel):
    """On Windows these would open a stream, a device, another drive, or a different (hidden/.part) file."""
    monkeypatch.setattr(F, "_WINDOWS", True)
    (tmp_path / "sub").mkdir()
    with pytest.raises(F.FileError) as e: F.resolve_rel(str(tmp_path), rel)
    assert e.value.status in (400, 404)


def test_resolve_rel_windows_rules_leave_normal_names_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(F, "_WINDOWS", True)
    (tmp_path / "sub").mkdir(); (tmp_path / "sub" / "photo 1.jpg").write_text("x")
    assert F.resolve_rel(str(tmp_path), "sub/photo 1.jpg").endswith("photo 1.jpg")
    if sys.platform.startswith("win"): return                     # on NTFS '12:30.jpg' would be a stream of file '12'
    monkeypatch.setattr(F, "_WINDOWS", False)                    # Linux/macOS: ':' is an ordinary file-name character
    (tmp_path / "12:30.jpg").write_text("x")
    assert F.resolve_rel(str(tmp_path), "12:30.jpg").endswith("12:30.jpg")


def test_received_notification_text_is_not_double_escaped(monkeypatch):
    """Windows/macOS get the raw name (toast XML-escapes it, osascript takes argv); only Linux escapes its markup body."""
    import ccc.platform
    got = []
    monkeypatch.setattr(ccc.platform, "get_platform", lambda: type("P", (), {"notify": lambda self, *a: got.append(a)})())
    F.notify_received("Tom & Jerry <1>.jpg")
    assert got == [("Received from phone", "Tom & Jerry <1>.jpg")]
