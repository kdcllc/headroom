"""CleanSession: the whole clean workflow without GTK, threads or a real machine (ADR 0001)."""

import threading

import pytest

from headroom.application.ports import ScanSettings
from headroom.application.session import CleanSession
from headroom.domain import ratings
from headroom.domain.models import CleanerDef, CleanPlan, CleanReport, Entry, Option, RunningSpec, ScanResult
from headroom.domain.paths import SafetyPolicy


class FakeConfig(dict):
    def __init__(self, **over):
        super().__init__(dry_run=False, dry_run_default=True, show_advanced=False, excluded_paths=[],
                         preview_excludes=[], user_file_method="trash")
        self.update(over)
        self.saved = 0

    def set(self, key, value):
        self[key] = value

    def save(self):
        self.saved += 1


class FakeRegistry:
    def __init__(self, policy, cleaners=(), errors=()):
        self.policy, self.cleaners, self.errors = policy, list(cleaners), list(errors)


class FakeBackend:
    def __init__(self, *, helper=True, running_names=(), restore_fails=()):
        self.helper = helper
        self.running_names = set(running_names)
        self.restore_fails = set(restore_fails)
        self.calls = []
        self.restored = []
        self.report = CleanReport(dry_run=False)
        self.rescan_rows = {}

    def helper_installed(self):
        return self.helper

    def load_registry(self, policy):
        self.calls.append(("load_registry", list(policy.user_excluded)))
        return FakeRegistry(policy, errors=["bad.json: nope"])

    def scan(self, registry, settings, cancel, on_cleaner, progress, max_workers):
        self.calls.append(("scan", max_workers, settings.helper_available))
        c, rows = cleaner_with("cache", ("safe", 10))
        on_cleaner(c, rows, False)

    def scan_cleaners(self, registry, cleaner_ids, settings):
        self.calls.append(("scan_cleaners", set(cleaner_ids)))
        for cid in sorted(cleaner_ids):
            if cid in self.rescan_rows:
                yield self.rescan_rows[cid]

    def measure_root(self):
        return {"journal.vacuum": 5}, {"snap_retain": 2}

    def running(self, specs):
        self.calls.append(("running", len(specs)))
        return [bool(set(s.process_names) & self.running_names) for s in specs]

    def clean(self, plan, policy, *, allow_permanent, cancel, progress, on_item):
        self.calls.append(("clean", plan.dry_run, allow_permanent))
        return self.report

    def restore(self, trashed_path):
        if trashed_path in self.restore_fails:
            raise OSError("gone")
        self.restored.append(trashed_path)


def row(cleaner, oid, rating="safe", size=100, *, key=None, entries=True, closed=False, report_only=False,
        size_known=True, running=None, running_now=False):
    opt = Option(id=oid, label=oid, description="", rating=rating, requires_app_closed=closed,
                 report_only=report_only)
    cleaner.options.append(opt)
    ents = [Entry(path=f"/home/u/.cache/{oid}", root="/home/u/.cache", size=size)] if entries else []
    return ScanResult(key=key or oid, option=opt, cleaner=cleaner, label=oid, entries=ents, size=size,
                      size_known=size_known, running=running, running_now=running_now)


def cleaner_with(cid, *specs, process=None):
    c = CleanerDef(id=cid, label=cid.title(), category="User Caches", options=[],
                   running=RunningSpec(process_names=[process] if process else []))
    rows = [row(c, f"{cid}.{rating}{i}", rating, size) for i, (rating, size) in enumerate(specs)]
    return c, rows


@pytest.fixture
def backend():
    return FakeBackend()


@pytest.fixture
def session(backend):
    return CleanSession(backend, FakeConfig())


# ---------------------------------------------------------------------------- launch
def test_dry_run_starts_from_the_stored_default(backend):
    cfg = FakeConfig(dry_run=False, dry_run_default=True)
    s = CleanSession(backend, cfg)
    assert cfg["dry_run"] is True and s.dry_run
    assert s.helper_available is True
    assert CleanSession(FakeBackend(helper=False), FakeConfig()).helper_available is False


# ----------------------------------------------------------------- pre-selection rules
def test_only_safe_rows_of_an_idle_app_are_preselected(session):
    c, (safe, caution, advanced) = cleaner_with("app", ("safe", 1), ("caution", 2), ("advanced", 3))
    session.apply_cleaner(c, [safe, caution, advanced], running=False)
    assert session.selected == {safe.key}


def test_nothing_is_preselected_while_the_app_runs(session):
    c, (safe,) = cleaner_with("app", ("safe", 1))
    session.apply_cleaner(c, [safe], running=True)
    assert session.selected == set()


def test_running_rows_unknown_sizes_and_report_only_rows_are_not_preselected(session):
    c = CleanerDef(id="c", label="C", category="User Caches", options=[])
    busy = row(c, "c.busy", running_now=True)
    unknown = row(c, "c.unknown", size_known=False)
    report = row(c, "c.report", report_only=True)
    empty = row(c, "c.empty", entries=False)
    session.apply_cleaner(c, [busy, unknown, report, empty], running=False)
    assert session.selected == set()


def test_a_row_the_user_cleared_is_not_reselected_by_a_rescan(session):
    c, (safe,) = cleaner_with("app", ("safe", 1))
    session.apply_cleaner(c, [safe], running=False)
    session.set_selected([safe.key], False)
    session.apply_cleaner(c, [safe], running=False)
    assert session.selected == set()


def test_rows_gone_after_a_rescan_leave_results_and_selection(session):
    c, (a, b) = cleaner_with("app", ("safe", 1), ("safe", 2))
    session.apply_cleaner(c, [a, b], running=False)
    session.apply_cleaner(c, [a], running=False)
    assert set(session.results) == {a.key} and session.selected == {a.key}


def test_a_row_that_became_unselectable_is_dropped_from_the_selection(session):
    c, (a,) = cleaner_with("app", ("safe", 1))
    session.apply_cleaner(c, [a], running=False)
    a.unavailable = "helper missing"
    session.apply_cleaner(c, [a], running=False)
    assert session.selected == set()


# ------------------------------------------------------------------ selection & visibility
def test_set_selected_skips_hidden_and_unselectable_rows_and_reports_touched_cleaners(session):
    c, (safe, adv) = cleaner_with("app", ("safe", 1), ("advanced", 2))
    report = row(c, "app.report", report_only=True)
    session.apply_cleaner(c, [safe, adv, report], running=False)
    session.selected.clear()
    touched = session.set_selected([safe.key, adv.key, report.key, "missing"], True)
    assert session.selected == {safe.key} and touched == {"app"}
    session.config["show_advanced"] = True
    session.set_selected([adv.key], True)
    assert session.selected == {safe.key, adv.key}


def test_hiding_advanced_items_drops_them_from_the_selection(session):
    session.config["show_advanced"] = True
    c, (adv,) = cleaner_with("app", ("advanced", 2))
    session.apply_cleaner(c, [adv], running=False)
    session.set_selected([adv.key], True)
    session.config["show_advanced"] = False
    assert session.selected_results() == []        # hidden rows never reach a plan
    session.drop_hidden_selection()
    assert session.selected == set()


def test_safe_keys_skip_running_apps_and_rows(session):
    c1, (idle_safe, idle_caution) = cleaner_with("idle", ("safe", 1), ("caution", 1))
    c2, (busy_safe,) = cleaner_with("busy", ("safe", 1))
    session.apply_cleaner(c1, [idle_safe, idle_caution], running=False)
    session.apply_cleaner(c2, [busy_safe], running=True)
    assert session.safe_keys() == [idle_safe.key]


def test_selected_size_counts_overlapping_options_once(session):
    c, (a, b) = cleaner_with("app", ("safe", 300), ("safe", 500))
    a.option.overlap = b.option.overlap = "same-bytes"
    session.apply_cleaner(c, [a, b], running=False)
    assert session.selected_size() == 500


# ------------------------------------------------------------------------------- scan
def test_scan_loads_a_fresh_policy_from_the_snapshot_and_reports_rows(session, backend):
    session.config["excluded_paths"] = ["~/keep"]
    settings = session.begin_scan()
    assert settings is not None and session.scanning
    assert session.begin_scan() is None                 # one scan at a time
    seen = []
    session.run_scan(settings, threading.Event(), on_registry=seen.append,
                     on_cleaner=lambda c, rows, running: seen.append((c.id, len(rows))),
                     progress=lambda *a: None, max_workers=3)
    assert backend.calls[:2] == [("load_registry", ["~/keep"]), ("scan", 3, True)]
    assert seen[1] == ("cache", 1)
    assert session.apply_registry(seen[0]) == ["bad.json: nope"]
    assert session.policy is seen[0].policy
    session.finish_scan()
    assert not session.scanning and session.scanned_once


def test_no_scan_while_cleaning_and_no_clean_while_scanning(session):
    assert session.begin_clean()
    assert session.begin_scan() is None
    session.finish_clean(CleanReport(dry_run=True), CleanPlan([], dry_run=True))
    assert session.begin_scan() is not None
    assert session.begin_clean() is False


def test_settings_snapshot_is_independent_of_later_changes(session):
    session.apply_root_sizes({"journal.vacuum": 7}, {"k": 1})
    snap = session.settings()
    session.config["dry_run"] = False                  # it started True (seeded from the default)
    session.root_sizes["journal.vacuum"] = 99
    assert snap.root_sizes == {"journal.vacuum": 7} and snap.config["dry_run"] is True
    assert isinstance(snap, ScanSettings) and snap.helper_available


def test_measure_root_goes_through_the_backend(session):
    assert session.measure_root() == ({"journal.vacuum": 5}, {"snap_retain": 2})


def test_rescan_only_asks_for_the_given_cleaners(session, backend):
    assert list(session.run_rescan({"app"}, session.settings())) == []   # no registry yet
    session.apply_registry(FakeRegistry(SafetyPolicy(home="/tmp")))
    c, rows = cleaner_with("app", ("safe", 1))
    backend.rescan_rows["app"] = (c, rows, False)
    assert list(session.run_rescan({"app", "other"}, session.settings())) == [(c, rows, False)]
    assert backend.calls[-1] == ("scan_cleaners", {"app", "other"})


# -------------------------------------------------------------------- running-app guard
def test_guard_lists_running_apps_once_and_ignores_rows_that_need_no_closing(session, backend):
    backend.running_names = {"editor"}
    c, _ = cleaner_with("editor", process="editor")
    a = row(c, "editor.a", closed=True)
    b = row(c, "editor.b", closed=True)
    free = row(c, "editor.free")
    assert session.running_conflicts([a, b, free]) == [("editor", "Editor")]
    assert backend.calls[-1] == ("running", 1)          # one process snapshot, one spec per app


def test_guard_uses_a_rows_own_running_spec(session, backend):
    backend.running_names = {"busyapp"}
    c = CleanerDef(id="caches", label="Caches", category="User Caches", options=[])
    busy = row(c, "caches.busy", key="caches:busy", running=RunningSpec(process_names=["busyapp"]))
    idle_ = row(c, "caches.idle", key="caches:idle", running=RunningSpec(process_names=["idleapp"]))
    assert session.running_conflicts([busy, idle_]) == [("caches:busy", "caches.busy")]


def test_guard_without_closable_rows_never_asks_the_backend(session, backend):
    c, rows = cleaner_with("app", ("safe", 1))
    assert session.running_conflicts(rows) == []
    assert not any(call[0] == "running" for call in backend.calls)


# ------------------------------------------------------------------------------ plans
def test_plan_follows_dry_run_skip_and_saved_preview_exclusions(session):
    c, (a, b) = cleaner_with("app", ("safe", 1), ("safe", 2))
    session.apply_cleaner(c, [a, b], running=False)
    excluded = a.entries[0].path                      # Preview exclusions are paths
    session.save_preview_excludes({excluded})
    assert session.config["preview_excludes"] == [excluded]
    assert [i.result.key for i in session.build_plan(set()).items] == [b.key]
    assert {i.result.key for i in session.build_plan(set(), with_excludes=False).items} == {a.key, b.key}
    session.config["dry_run"] = True
    assert session.build_plan(set()).dry_run is True
    a.option.requires_app_closed = True                # the guard's "Skip these items" answer
    assert [i.result.key for i in session.build_plan({"app"}, with_excludes=False).items] == [b.key]


# ------------------------------------------------------------------------------ clean
def test_clean_round_trip_records_trash_and_returns_cleaners_to_rescan(session, backend):
    c, rows = cleaner_with("app", ("safe", 1))
    plan = CleanPlan(items=[], dry_run=False)
    from headroom.domain.models import PlanItem
    plan.items.append(PlanItem(rows[0], rows[0].entries, [], []))
    backend.report = CleanReport(dry_run=False, trashed=[("/a", "/trash/a")])
    assert session.begin_clean()
    report = session.run_clean(plan, session.policy, allow_permanent=False, cancel=threading.Event(),
                               progress=lambda *a: None, on_item=lambda r: None)
    assert session.finish_clean(report, plan) == {"app"}
    assert not session.cleaning and session.last_report is report and session.last_plan is plan
    assert session.last_trashed == [("/a", "/trash/a")]
    assert backend.calls[-1] == ("clean", False, False)


def test_a_dry_run_rescans_nothing(session):
    session.begin_clean()
    assert session.finish_clean(CleanReport(dry_run=True), CleanPlan([], dry_run=True)) == set()


def test_permanent_deletion_needs_the_setting_or_an_explicit_answer(session):
    assert session.allow_permanent(False) is False
    assert session.allow_permanent(True) is True
    session.config["user_file_method"] = "delete"
    assert session.allow_permanent(False) is True


def test_delete_instead_plan_turns_refused_trash_moves_into_deletes():
    entries = [Entry(path="/media/u/usb/a.iso", root="/media/u/usb", size=5, action="trash"),
               Entry(path="/media/u/usb/b.iso", root="/media/u/usb", size=7, action="trash")]
    plan = CleanSession.delete_instead_plan(entries)
    assert plan.dry_run is False and len(plan.items) == 1
    assert plan.items[0].result.size == 12
    assert all(e.action == "delete" for e in plan.items[0].entries)


def test_undo_restores_what_it_can_and_reports_the_rest(session, backend):
    backend.restore_fails = {"/trash/b"}
    session.last_trashed = [("/a", "/trash/a"), ("/b", "/trash/b")]
    out = session.undo_trash()
    assert out.restored == 1 and out.errors == ["/b: gone"]
    assert backend.restored == ["/trash/a"] and session.last_trashed == []


def test_preference_changes_reach_the_policy(session):
    c, (adv,) = cleaner_with("app", ("advanced", 2))
    session.config["show_advanced"] = True
    session.apply_cleaner(c, [adv], running=False)
    session.set_selected([adv.key], True)
    session.config.update(excluded_paths=["/home/u/keep"], show_advanced=False)
    session.preferences_changed()
    assert session.policy.user_excluded == ["/home/u/keep"]
    assert session.selected == set()


# ------------------------------------------------------------------------- rating rules
@pytest.mark.parametrize("rating,show,expected", [("safe", False, True), ("caution", False, True),
                                                  ("advanced", False, False), ("advanced", True, True)])
def test_visibility(rating, show, expected):
    c = CleanerDef(id="c", label="C", category="User Caches", options=[])
    assert ratings.visible(row(c, "c.x", rating), show_advanced=show) is expected


def test_preselect_is_a_safe_choice_with_a_known_size():
    c = CleanerDef(id="c", label="C", category="User Caches", options=[])
    unknown = row(c, "c.u", size_known=False)
    assert ratings.is_safe_choice(unknown, app_running=False)
    assert not ratings.preselect(unknown, app_running=False)
    assert not ratings.is_safe_choice(row(c, "c.s"), app_running=True)
