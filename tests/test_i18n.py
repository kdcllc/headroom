"""i18n: N_ marker, English JSONL beside translated display, JSON string extractor."""

import ast
import gettext
import importlib.util
import os
import subprocess
import sys

import pytest

from headroom import i18n
from headroom.domain import paths, planner
from headroom.domain.models import CleanerDef, Option, Target
from headroom.infrastructure import deleter as deleter_mod
from headroom.infrastructure import privileged, trash
from headroom.infrastructure.deleter import Deleter
from headroom.infrastructure.log import CleanLog, read_log
from headroom.infrastructure.scanner import ScanContext, scan_option

from .conftest import ROOT, write

SCRIPT = os.path.join(ROOT, "scripts", "extract_json_strings.py")


class FakeFr(gettext.NullTranslations):
    def gettext(self, message):
        return "FR:" + message


@pytest.fixture
def french(monkeypatch):
    """Install a fake non-English catalogue behind i18n._ (and keep it local)."""
    monkeypatch.setattr(i18n, "translation", FakeFr())


def _rows(policy, targets, method="delete"):
    opt = Option(id="t.opt", label="T", description="", rating="safe", targets=targets,
                 method=method)
    c = CleanerDef(id="t", label="T", category="User Caches", options=[opt])
    return scan_option(opt, c, ScanContext(policy=policy))


def test_n_marker_is_identity():
    assert i18n.N_("some reason") == "some reason"


def test_msg_translates_only_on_display(french):
    msg = i18n.Msg("{path} already exists", path="/x")
    assert msg.english == "/x already exists"
    assert str(msg) == "FR:{path} already exists".format(path="/x")


def test_core_exceptions_and_verdicts_translate_on_display(french, policy):
    err = trash.TrashError("trash info has no original path")
    assert err.english == "trash info has no original path"
    assert str(err).startswith("FR:")
    herr = privileged.HelperError("helper failed ({code}): {detail}", code=3, detail="x")
    assert herr.english == "helper failed (3): x"
    assert str(herr).startswith("FR:")
    v = policy.check("relative/path")
    assert v.reason == "not an absolute path"
    assert v.text == "FR:not an absolute path"


def test_english_jsonl_log_beside_translated_display(home, policy, tmp_path, french):
    write(home / ".cache/app/f", b"x" * 100)
    rows = _rows(policy, [Target("contents", str(home / ".cache/app"))])
    os.chmod(home / ".cache/app", 0o500)  # unlink fails: a per-item error
    log = CleanLog(str(tmp_path / "log"))
    try:
        rep = Deleter(policy, dry_run=False, log=log).run(planner.build_plan(rows, dry_run=False))
    finally:
        os.chmod(home / ".cache/app", 0o700)
    assert rep.items[0].errors >= 1
    assert all(m.startswith("FR:") for m in rep.items[0].messages)
    errors = [r["error"] for r in read_log(log.path) if r.get("result") == "error"]
    assert errors and all("FR:" not in e for e in errors)


def test_already_gone_with_translation_is_skipped_not_refused(home, policy, tmp_path, french):
    write(home / ".cache/app/f", b"x" * 100)
    rows = _rows(policy, [Target("contents", str(home / ".cache/app"))])
    os.unlink(home / ".cache/app/f")
    log = CleanLog(str(tmp_path / "log"))
    rep = Deleter(policy, dry_run=False, log=log).run(planner.build_plan(rows, dry_run=False))
    results = [r["result"] for r in read_log(log.path) if r.get("path")]
    assert "skipped" in results and "refused" not in results
    assert rep.items[0].errors == 0


def test_deleter_has_no_local_underscore_shadowing():
    tree = ast.parse(open(deleter_mod.__file__, encoding="utf-8").read())
    for node in ast.walk(tree):
        if isinstance(node, ast.Tuple) and isinstance(node.ctx, ast.Store):
            assert not any(isinstance(e, ast.Name) and e.id == "_" for e in node.elts)


# -- extractor ---------------------------------------------------------------

def _load_extractor():
    spec = importlib.util.spec_from_file_location("extract_json_strings", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run(*args):
    return subprocess.run([sys.executable, "-B", SCRIPT, *args], capture_output=True, text=True,
                          timeout=60, check=True, shell=False, env={"LANG": "C"}).stdout


def test_extractor_escapes_and_dedupes(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "a.json").write_text(
        '[{"label": "Say \\"hi\\" \\\\ now", "description": "line1\\nline2", '
        '"options": [{"label": "Dup", "description": ""}, {"label": "Dup"}]}]', encoding="utf-8")
    (tmp_path / "sub" / "b.json").write_text('{"label": "Dup", "id": "not-a-label"}',
                                             encoding="utf-8")
    out = _run(str(tmp_path))
    lines = out.splitlines()
    assert lines == sorted(lines) and len(lines) == len(set(lines)) == 3
    assert r'_("Say \"hi\" \\ now")' in lines
    assert r'_("line1\nline2")' in lines
    assert '_("Dup")' in lines
    mod = _load_extractor()
    for line in lines:  # each line is a well-formed Python call on one string literal
        call = ast.parse(line).body[0].value
        assert call.func.id == "_" and isinstance(call.args[0].value, str)
    assert [ast.parse(x).body[0].value.args[0].value for x in lines] == sorted(
        mod.collect(str(tmp_path)))


def test_extractor_real_data_is_deterministic_and_has_known_cleaner():
    first, second = _run(), _run()
    assert first == second
    lines = first.splitlines()
    assert len(lines) == len(set(lines)) > 50
    assert any("Hugging Face" in line for line in lines)
    for line in lines:
        ast.parse(line)


def test_make_pot_wiring():
    text = open(os.path.join(ROOT, "Makefile"), encoding="utf-8").read()
    recipe = text.split("\npot:\n", 1)[1].split("\n\n", 1)[0]
    assert "scripts/extract_json_strings.py" in recipe and "--keyword=N_" in recipe


def test_cleaner_labels_translated_at_load(home, french):
    from headroom.infrastructure import registry
    reg = registry.load_registry(registry.default_data_dir(), custom_dir="", discover=False,
                                 strict=True)
    assert all(c.label.startswith("FR:") for c in reg.cleaners)
    assert paths  # core stays importable without a toolkit


def _log_errors(log):
    log.close()
    return [r["error"] for r in read_log(log.path) if r.get("error")]


def test_trash_error_english_in_log_translated_in_messages(home, policy, tmp_path, french):
    write(home / "Downloads/a.deb", b"x")
    rows = _rows(policy, [Target("glob", str(home / "Downloads/*.deb"))], "trash")

    def fail(p):
        raise trash.TrashError("{path} already exists", path=p)
    log = CleanLog(str(tmp_path / "log"))
    rep = Deleter(policy, dry_run=False, log=log, trash_func=fail).run(
        planner.build_plan(rows, dry_run=False))
    assert rep.items[0].messages and all("FR:" in m for m in rep.items[0].messages)
    errors = _log_errors(log)
    assert errors and all("FR:" not in e for e in errors)
    assert any("already exists" in e for e in errors)


def test_helper_error_english_in_log_translated_in_messages(home, policy, tmp_path, french):
    opt = Option(id="r", label="R", description="", rating="safe", root=True, method="root_action")
    c = CleanerDef(id="sys", label="S", category="System", options=[opt])
    from headroom.domain.models import ScanResult
    rows = [ScanResult(key="r0", option=opt, cleaner=c, label="R0",
                       root_actions=[{"id": "apt.clean"}], size=5)]

    def boom(actions):
        raise privileged.HelperError("helper failed ({code}): {detail}", code=3, detail="x")
    log = CleanLog(str(tmp_path / "log"))
    rep = Deleter(policy, dry_run=False, log=log, root_runner=boom).run(
        planner.build_plan(rows, dry_run=False))
    assert rep.items[0].messages and all("FR:" in m for m in rep.items[0].messages)
    errors = _log_errors(log)
    assert errors == ["helper failed (3): x"]


def test_safety_error_english_in_log_translated_in_messages(home, policy, tmp_path, french,
                                                            monkeypatch):
    write(home / ".cache/app/f", b"x" * 100)
    rows = _rows(policy, [Target("file", str(home / ".cache/app/f"))], "truncate")

    def boom(self, e, st, stats, content):
        raise deleter_mod.SafetyError(i18n.N_("file changed before truncation"))
    monkeypatch.setattr(Deleter, "_truncate", boom)
    log = CleanLog(str(tmp_path / "log"))
    rep = Deleter(policy, dry_run=False, log=log).run(planner.build_plan(rows, dry_run=False))
    assert rep.items[0].messages and all("FR:file changed before truncation" in m for m in rep.items[0].messages)
    errors = _log_errors(log)
    assert errors == [f"{rows[0].entries[0].path}: file changed before truncation"]
