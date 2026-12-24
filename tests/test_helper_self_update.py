"""helper --self-update: verification chain, cleanup and download guards (all I/O faked)."""

import hashlib
import io
import json
import os
import urllib.error
import urllib.request

import pytest

from tests.conftest import load_helper

DEB_BYTES = b"fake deb payload"
DEB_SHA = hashlib.sha256(DEB_BYTES).hexdigest()


@pytest.fixture
def upd(tmp_path, monkeypatch):
    """The helper with downloads and run() faked; ``upd.calls`` records every run() argv."""
    mod = load_helper()
    parent = tmp_path / "vartmp"
    parent.mkdir()
    monkeypatch.setattr(mod, "UPDATE_TMP_PARENT", str(parent))
    mod.parent = parent
    mod.calls = []
    mod.sums = f"{DEB_SHA}  headroom_latest_all.deb\n"
    mod.deb = DEB_BYTES
    mod.meta = "Package: headroom\nVersion: 9.0.0\nArchitecture: all\n"
    mod.installed = "1.0.0"
    mod.compare_rc = 0
    mod.apt_rc = 0

    def download(name, dest, limit):
        data = mod.sums.encode() if name == mod.UPDATE_SUMS else mod.deb
        with open(dest, "wb") as fh:
            fh.write(data)

    def fake_run(argv, timeout=1800, extra_env=None):
        mod.calls.append(argv)
        if argv[0] == "dpkg-deb":
            return 0, mod.meta, ""
        if argv[0] == "dpkg-query":
            return 0, mod.installed, ""
        if argv[0] == "dpkg":
            return mod.compare_rc, "", ""
        return mod.apt_rc, "", "apt boom" if mod.apt_rc else ""

    monkeypatch.setattr(mod, "_download", download)
    monkeypatch.setattr(mod, "run", fake_run)
    return mod


def _installs(mod):
    return [c for c in mod.calls if c[0] == "apt-get"]


def test_good_package_installs_with_exact_apt_argv(upd):
    line = upd.self_update()
    assert line == {"id": "self.update", "ok": True, "version": "9.0.0", "previous": "1.0.0", "stderr_tail": ""}
    (argv,) = _installs(upd)
    assert argv[:-1] == [
        "apt-get",
        "install",
        "-y",
        "--no-install-recommends",
        "--no-remove",
        "-o",
        "DPkg::Lock::Timeout=120",
    ]
    assert os.path.isabs(argv[-1]) and argv[-1].endswith("/headroom_latest_all.deb")
    assert argv[-1].startswith(str(upd.parent))
    assert list(upd.parent.iterdir()) == []  # temp dir removed


def _fail_cases():
    return [
        ("checksum mismatch", dict(deb=b"tampered")),
        ("no checksum line", dict(sums=f"{DEB_SHA}  other.deb\n")),
        ("no checksum line", dict(sums="")),
        ("no checksum line", dict(sums=f"{DEB_SHA[:-1]}  headroom_latest_all.deb\n")),
        ("unexpected package identity", dict(meta="Package: evil\nVersion: 9.0.0\nArchitecture: all\n")),
        ("unexpected package identity", dict(meta="Package: headroom\nVersion: 9.0.0\nArchitecture: amd64\n")),
        ("invalid package version", dict(meta="Package: headroom\nVersion: ;rm\nArchitecture: all\n")),
        ("not newer", dict(compare_rc=1)),
        ("apt-get install failed", dict(apt_rc=100)),
    ]


@pytest.mark.parametrize("error,over", _fail_cases())
def test_failures_report_not_ok_and_never_install(upd, error, over):
    for k, v in over.items():
        setattr(upd, k, v)
    line = upd.self_update()
    assert line["id"] == "self.update" and line["ok"] is False
    assert error in line["error"]
    assert bool(_installs(upd)) == (error == "apt-get install failed")
    assert list(upd.parent.iterdir()) == []  # temp dir removed in every case


def test_apt_failure_keeps_versions_and_stderr(upd):
    upd.apt_rc = 100
    line = upd.self_update()
    assert (line["version"], line["previous"], line["stderr_tail"]) == ("9.0.0", "1.0.0", "apt boom")


def test_download_exception_is_reported_and_cleaned(upd, monkeypatch):
    def boom(name, dest, limit):
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(upd, "_download", boom)
    line = upd.self_update()
    assert line["ok"] is False and "URLError" in line["error"] and not upd.calls
    assert list(upd.parent.iterdir()) == []


def test_sums_line_with_binary_marker_is_accepted(upd):
    upd.sums = f"{DEB_SHA} *headroom_latest_all.deb\n"
    assert upd.self_update()["ok"] is True


def test_main_self_update_exit_codes_and_output(upd, monkeypatch, capsys):
    monkeypatch.setattr(upd.os, "geteuid", lambda: 0)
    monkeypatch.setattr(upd.os, "umask", lambda m: 0)
    monkeypatch.setattr(upd.os, "chdir", lambda p: None)
    assert upd.main(["--self-update"]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True
    upd.apt_rc = 1
    assert upd.main(["--self-update"]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_main_self_update_requires_root(upd, monkeypatch, capsys):
    monkeypatch.setattr(upd.os, "geteuid", lambda: 1000)
    assert upd.main(["--self-update"]) == 2
    assert upd.calls == [] and "root" in capsys.readouterr().err


def test_self_update_is_not_a_plan_action(upd):
    assert "self.update" not in upd.ACTIONS
    assert "self.update" not in upd.PARAMS


# ------------------------------------------------------------------ download guards
@pytest.mark.parametrize(
    "url,ok",
    [
        ("https://github.com/kdcllc/headroom/x", True),
        ("https://objects.githubusercontent.com/a", True),
        ("https://release-assets.githubusercontent.com/a", True),
        ("http://github.com/x", False),
        ("https://evil.example/x", False),
        ("https://github.com.evil.example/x", False),
        ("https://evilgithub.com/x", False),
        ("file:///etc/passwd", False),
    ],
)
def test_redirect_allowed(url, ok):
    assert load_helper()._redirect_allowed(url) is ok


def test_safe_redirect_refuses_foreign_and_http_targets():
    mod = load_helper()
    h = mod._SafeRedirect()
    req = urllib.request.Request("https://github.com/a")
    for bad in ("http://github.com/b", "https://evil.example/b"):
        with pytest.raises(urllib.error.URLError):
            h.redirect_request(req, io.BytesIO(b""), 302, "Found", {}, bad)
    new = h.redirect_request(req, io.BytesIO(b""), 302, "Found", {}, "https://objects.githubusercontent.com/b")
    assert new.full_url == "https://objects.githubusercontent.com/b"


class _Opener:
    def __init__(self, data):
        self.data = data

    def open(self, url, timeout=None):
        self.url, self.timeout = url, timeout
        return _Resp(self.data)


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()
        return False


def test_download_writes_file_from_pinned_url(tmp_path, monkeypatch):
    mod = load_helper()
    op = _Opener(b"abc" * 10)
    monkeypatch.setattr(mod.urllib.request, "build_opener", lambda *h: op)
    dest = tmp_path / "f"
    mod._download("SHA256SUMS", str(dest), 1000)
    assert dest.read_bytes() == b"abc" * 10
    assert op.url == mod.UPDATE_BASE + "SHA256SUMS" and op.timeout == mod.UPDATE_HTTP_TIMEOUT


def test_download_size_cap_aborts(tmp_path, monkeypatch):
    mod = load_helper()
    monkeypatch.setattr(mod.urllib.request, "build_opener", lambda *h: _Opener(b"x" * 200_000))
    with pytest.raises(ValueError, match="size limit"):
        mod._download("headroom_latest_all.deb", str(tmp_path / "f"), 100_000)


def test_download_at_exact_limit_is_allowed(tmp_path, monkeypatch):
    mod = load_helper()
    monkeypatch.setattr(mod.urllib.request, "build_opener", lambda *h: _Opener(b"x" * 100))
    mod._download("SHA256SUMS", str(tmp_path / "f"), 100)
    assert (tmp_path / "f").stat().st_size == 100


def test_download_refuses_disallowed_base_url(tmp_path, monkeypatch):
    mod = load_helper()
    monkeypatch.setattr(mod, "UPDATE_BASE", "http://github.com/x/")
    monkeypatch.setattr(mod.urllib.request, "build_opener", lambda *h: pytest.fail("opener must not be built"))
    with pytest.raises(ValueError):
        mod._download("SHA256SUMS", str(tmp_path / "f"), 100)
