"""Update domain rules, check use case, GitHubUpdateSource adapter and the __main__ restart hook."""

import http.client
import io
import json
import subprocess
import sys
import types
import urllib.error

import pytest

from headroom import __version__
from headroom.application import updates as app_updates
from headroom.domain import updates
from headroom.infrastructure import privileged
from headroom.infrastructure.config import Config
from headroom.infrastructure.updates import GitHubUpdateSource

DAY = updates.CHECK_INTERVAL


# ------------------------------------------------------------------ compare_versions
@pytest.mark.parametrize(
    "a,b,want",
    [
        ("1.0.0", "1.0.0", 0),
        ("1.0.1", "1.0.0", 1),
        ("1.10.0", "1.9.0", 1),
        ("1.0~rc1", "1.0", -1),
        ("1.0", "1.0~rc1", 1),
        ("1.0-2", "1.0-1", 1),
        ("1:0.1", "2.0", 1),
        ("1.0+b1", "1.0", 1),
        ("1.0a", "1.0", 1),
        ("1.0.0", "1.0", 1),
        ("0.1.0+r7", "0.1.0+r8", -1),
        ("0.1.0+r9", "0.1.0+r10", -1),
        ("0.1.0+r99", "0.2.0+r1", -1),
        ("0.1.0", "0.1.0+r1", -1),
        ("0.2.0", "0.2.0", 0),
    ],
)
def test_compare_versions_table_and_symmetry(a, b, want):
    assert updates.compare_versions(a, b) == want
    assert updates.compare_versions(b, a) == -want


# ------------------------------------------------------------------ parse_release
def _release(**over):
    obj = {
        "tag_name": "v9.0.0",
        "html_url": "https://github.com/kdcllc/headroom/releases/tag/v9.0.0",
        "body": "notes",
        "published_at": "2026-01-01T00:00:00Z",
        "draft": False,
        "prerelease": False,
        "assets": [{"name": "headroom_9.0.0_all.deb"}, {"name": "headroom_latest_all.deb"}, {"name": "SHA256SUMS"}],
    }
    obj.update(over)
    return obj


def test_parse_release_happy_path():
    rel = updates.parse_release(_release())
    assert rel == updates.ReleaseInfo(
        "9.0.0", "v9.0.0", "https://github.com/kdcllc/headroom/releases/tag/v9.0.0", "notes", "2026-01-01T00:00:00Z"
    )


def test_parse_release_truncates_notes_and_tolerates_missing_optionals():
    rel = updates.parse_release(_release(body="x" * 9000, published_at=None))
    assert len(rel.notes) == updates.MAX_NOTES_CHARS and rel.published_at == ""
    assert updates.parse_release(_release(body=None)).notes == ""


def _names(*names):
    return [{"name": n} for n in names]


@pytest.mark.parametrize(
    "obj",
    [
        ["not", "a", "dict"],
        None,
        _release(draft=True),
        _release(prerelease=True),
        _release(assets=_names("headroom_9.0.0_all.deb", "SHA256SUMS")),  # no latest
        _release(assets=_names("headroom_9.0.0_all.deb", "headroom_latest_all.deb")),  # no SUMS
        _release(
            assets=_names("headroom_9.0.0_all.deb", "headroom_9.0.1_all.deb", "headroom_latest_all.deb", "SHA256SUMS")
        ),  # two versioned
        _release(assets=_names("headroom_latest_all.deb", "SHA256SUMS")),  # none versioned
        _release(assets=_names("headroom_9.0.0_all.deb\n", "headroom_latest_all.deb", "SHA256SUMS")),
        _release(assets="nope"),
        _release(assets=[{"name": 3}]),
        _release(html_url="https://evil.example/kdcllc/headroom/releases/x"),
        _release(html_url=None),
        _release(tag_name=None),
    ],
)
def test_parse_release_rejections(obj):
    with pytest.raises(updates.UpdateBadResponse):
        updates.parse_release(obj)


# ------------------------------------------------------------------ fetch_latest
class _Resp:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n=-1):
        return self.body if n < 0 else self.body[:n]


def _opener(body=None, exc=None, seen=None):
    def urlopen(req, timeout=None):
        if seen is not None:
            seen.append((req, timeout))
        if exc is not None:
            raise exc
        return _Resp(body)

    return urlopen


def _src(urlopen=None, **kw):
    return GitHubUpdateSource(urlopen=urlopen, **kw)


def _http_error(code):
    return urllib.error.HTTPError(updates.LATEST_API_URL, code, "x", {}, io.BytesIO(b""))


def test_fetch_latest_sends_expected_request_and_parses():
    seen = []
    rel = GitHubUpdateSource(urlopen=_opener(json.dumps(_release()).encode(), seen=seen)).fetch_latest()
    ((req, timeout),) = seen
    assert req.full_url == updates.LATEST_API_URL and req.get_method() == "GET"
    assert req.get_header("Accept") == "application/vnd.github+json"
    assert req.get_header("User-agent") == f"Headroom/{__version__}"
    assert timeout == updates.TIMEOUT and rel.version == "9.0.0"


@pytest.mark.parametrize(
    "code,cls",
    [
        (403, updates.UpdateRateLimited),
        (429, updates.UpdateRateLimited),
        (500, updates.UpdateBadResponse),
        (404, updates.UpdateBadResponse),
    ],
)
def test_fetch_latest_http_errors(code, cls):
    with pytest.raises(cls) as ei:
        _src(_opener(exc=_http_error(code))).fetch_latest()
    assert type(ei.value) is cls


@pytest.mark.parametrize(
    "exc",
    [
        urllib.error.URLError("down"),
        TimeoutError(),
        OSError("net"),
        http.client.IncompleteRead(b"par"),
        http.client.BadStatusLine("x"),
    ],
)
def test_fetch_latest_network_failures_are_offline(exc):
    with pytest.raises(updates.UpdateOffline):
        _src(_opener(exc=exc)).fetch_latest()


def test_fetch_latest_read_failure_is_offline():
    class Bad(_Resp):
        def read(self, n=-1):
            raise http.client.IncompleteRead(b"x")

    with pytest.raises(updates.UpdateOffline):
        _src(lambda req, timeout=None: Bad(b"")).fetch_latest()


@pytest.mark.parametrize(
    "body", [b"x" * (updates.MAX_RESPONSE_BYTES + 1), b"{not json", b"\xff\xfe", b"[" * 100000, b"[]", b"3"]
)
def test_fetch_latest_bad_bodies(body):
    with pytest.raises(updates.UpdateBadResponse):
        _src(_opener(body)).fetch_latest()


def test_error_messages_have_english_text():
    assert updates.UpdateOffline().english == "can't reach GitHub"
    assert "rate-limiting" in updates.UpdateRateLimited().english
    assert "unexpected" in updates.UpdateBadResponse().english


# ------------------------------------------------------------------ config keys
def test_config_defaults_and_sanitizing(tmp_path):
    cfg = Config({}, path=str(tmp_path / "c.json"))
    assert (cfg["auto_update_check"], cfg["last_update_check"], cfg["skipped_version"]) == (True, 0, "")
    bad = Config(
        {"auto_update_check": "yes", "last_update_check": -5, "skipped_version": "1.0; rm"},
        path=str(tmp_path / "c.json"),
    )
    assert bad["auto_update_check"] is True and bad["last_update_check"] == 0 and bad["skipped_version"] == ""
    huge = Config({"last_update_check": 10**30, "skipped_version": "1.2.3~rc1"})
    assert huge["last_update_check"] == 2**62 and huge["skipped_version"] == "1.2.3~rc1"
    assert Config({"skipped_version": "0.1.0\n"})["skipped_version"] == ""
    assert Config({"skipped_version": 12})["skipped_version"] == ""
    assert Config({"auto_update_check": False})["auto_update_check"] is False


# ------------------------------------------------------------------ due / check
@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.delenv(updates.ENV_DISABLE, raising=False)


def _cfg(tmp_path, **kw):
    return Config(kw, path=str(tmp_path / "cfg.json"))


def test_due_throttle_boundaries(tmp_path, enabled):
    now = 10_000_000.0
    assert updates.due(_cfg(tmp_path), now)  # never checked
    assert not updates.due(_cfg(tmp_path, last_update_check=int(now) - DAY + 1), now)
    assert updates.due(_cfg(tmp_path, last_update_check=int(now) - DAY), now)
    assert updates.due(_cfg(tmp_path, last_update_check=int(now) + 500), now)  # clock skew resets


def test_due_disabled_by_env_or_config(tmp_path, monkeypatch):
    now = 10_000_000.0
    monkeypatch.setenv(updates.ENV_DISABLE, "0")
    assert not updates.due(_cfg(tmp_path), now)
    monkeypatch.setenv(updates.ENV_DISABLE, "1")
    assert updates.due(_cfg(tmp_path), now)
    assert not updates.due(_cfg(tmp_path, auto_update_check=False), now)


class _FakeSource:
    def __init__(self, fetch):
        self.fetch_latest = fetch


def _rel(version="99.0.0"):
    return updates.ReleaseInfo(version, "v" + version, "https://github.com/kdcllc/headroom/releases/x", "", "")


def test_check_automatic_returns_newer_and_records_time_without_saving(tmp_path, enabled):
    cfg = _cfg(tmp_path)
    assert app_updates.check(cfg, 10_000_000.9, _FakeSource(lambda: _rel())) == _rel()
    assert cfg["last_update_check"] == 10_000_000
    assert not (tmp_path / "cfg.json").exists()  # check never saves


def test_check_not_due_does_not_fetch(tmp_path, enabled):
    cfg = _cfg(tmp_path, last_update_check=5000)

    def boom():
        raise AssertionError("fetched")

    assert app_updates.check(cfg, 5001, _FakeSource(boom)) is None
    assert cfg["last_update_check"] == 5000


def test_check_records_time_before_fetch_even_on_error(tmp_path, enabled):
    cfg = _cfg(tmp_path)

    def fail():
        raise updates.UpdateOffline()

    with pytest.raises(updates.UpdateOffline):
        app_updates.check(cfg, 10_007_777, _FakeSource(fail))
    assert cfg["last_update_check"] == 10_007_777


def test_check_not_newer_returns_none(tmp_path, enabled):
    assert app_updates.check(_cfg(tmp_path), 10_000_000, _FakeSource(lambda: _rel(__version__))) is None
    assert app_updates.check(_cfg(tmp_path), 10_000_000, _FakeSource(lambda: _rel("0.0.1"))) is None


def test_skip_honoured_only_for_automatic_checks(tmp_path, enabled):
    cfg = _cfg(tmp_path, skipped_version="99.0.0")
    assert app_updates.check(cfg, 10_000_000, _FakeSource(lambda: _rel("99.0.0"))) is None
    assert app_updates.check(cfg, 10_000_000, _FakeSource(lambda: _rel("99.0.0")), manual=True) == _rel("99.0.0")
    fresh = _cfg(tmp_path, skipped_version="99.0.0")
    assert app_updates.check(fresh, 10_000_000, _FakeSource(lambda: _rel("99.0.1"))) == _rel("99.0.1")


def test_manual_check_ignores_throttle_and_disabling(tmp_path, monkeypatch):
    monkeypatch.setenv(updates.ENV_DISABLE, "0")
    cfg = _cfg(tmp_path, auto_update_check=False, last_update_check=5000)
    assert app_updates.check(cfg, 5001, _FakeSource(lambda: _rel()), manual=True) == _rel()
    assert cfg["last_update_check"] == 5001


def test_is_newer():
    assert updates.is_newer(_rel("99.0.0")) and not updates.is_newer(_rel("99.0.0"), installed="99.0.0")


# ------------------------------------------------------------------ dpkg / self-install
def _can(helper_ok, dpkg_version):
    src = GitHubUpdateSource(helper_ok=lambda: helper_ok)
    src.installed_dpkg_version = lambda: dpkg_version
    return src.can_self_install()


def _run(returncode=0, stdout="", exc=None, seen=None):
    def run(argv, **kw):
        if seen is not None:
            seen.append((argv, kw))
        if exc:
            raise exc
        return subprocess.CompletedProcess(argv, returncode, stdout, "")

    return run


def test_installed_dpkg_version_ok_and_argv():
    seen = []
    assert GitHubUpdateSource(run=_run(stdout="1.2.3\n", seen=seen)).installed_dpkg_version() == "1.2.3"
    ((argv, kw),) = seen
    assert argv == ["dpkg-query", "-W", "-f=${Version}", "headroom"] and kw["shell"] is False


@pytest.mark.parametrize(
    "run", [_run(1, "1.0"), _run(0, "  \n"), _run(exc=FileNotFoundError()), _run(exc=subprocess.TimeoutExpired("x", 1))]
)
def test_installed_dpkg_version_none_on_failure(run):
    assert GitHubUpdateSource(run=run).installed_dpkg_version() is None


def test_can_self_install_needs_helper_and_matching_dpkg_version():
    assert _can(True, __version__) is True
    assert _can(False, __version__) is False
    assert _can(True, "0.0.0-other") is False
    assert _can(True, None) is False


# ------------------------------------------------------------------ __main__ restart
class _Exec(Exception):
    pass


def _run_main(monkeypatch, restart, have_usr_bin):
    class FakeApp:
        restart_requested = False

        def run(self, argv):
            self.restart_requested = restart
            return 0

    monkeypatch.setitem(sys.modules, "gi", types.SimpleNamespace(require_version=lambda *a: None))
    monkeypatch.setitem(sys.modules, "headroom.interfaces.app", types.SimpleNamespace(HeadroomApplication=FakeApp))
    monkeypatch.setattr("headroom.infrastructure.deleter.assert_rmtree_safe", lambda: None)
    calls = []

    def fake_execv(path, argv):
        calls.append((path, argv))
        raise _Exec

    monkeypatch.setattr("os.execv", fake_execv)
    monkeypatch.setattr("os.path.exists", lambda p: have_usr_bin if p == "/usr/bin/headroom" else False)
    from headroom import __main__ as entry

    try:
        return entry.main(), calls
    except _Exec:  # a real execv never returns
        return None, calls


def test_main_restart_execs_packaged_launcher(monkeypatch):
    code, calls = _run_main(monkeypatch, True, True)
    assert code is None and calls == [("/usr/bin/headroom", ["headroom"])]


def test_main_restart_falls_back_to_module_launch(monkeypatch):
    code, calls = _run_main(monkeypatch, True, False)
    assert code is None and calls == [(sys.executable, [sys.executable, "-m", "headroom"])]


def test_main_without_restart_never_execs(monkeypatch):
    code, calls = _run_main(monkeypatch, False, True)
    assert code == 0 and calls == []


# ------------------------------------------------------------------ install delegate
def test_install_delegates_to_privileged_run_self_update(monkeypatch):
    line = {"id": "self.update", "ok": True, "version": "9.0.0"}
    calls = []
    monkeypatch.setattr(privileged, "run_self_update", lambda: calls.append(1) or line)
    assert GitHubUpdateSource().install() is line
    assert calls == [1]
