"""The clean session: scan → select → plan → guard → clean → result → undo (ADR 0001).

Toolkit-free and thread-agnostic. State changes (``apply_*``, ``set_selected``, ``begin_*`` /
``finish_*``) belong to one thread, the GTK main loop in the app. The ``run_*`` methods only read a
snapshot and talk to the :class:`~headroom.application.ports.Backend`, so a front end may run them on
a worker and hand their callbacks back to its own thread.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from typing import Any

from ..domain import planner, ratings
from ..domain.models import (
    CleanerDef,
    CleanPlan,
    CleanReport,
    Entry,
    ItemResult,
    Option,
    PlanItem,
    RunningSpec,
    ScanResult,
    total_size,
)
from ..domain.paths import SafetyPolicy
from ..i18n import _
from .ports import Backend, ConfigStore, OnCleaner, OnProgress, RegistryView, ScanSettings


@dataclass
class UndoOutcome:
    restored: int = 0
    errors: list[str] = field(default_factory=lambda: [])


class CleanSession:
    def __init__(self, backend: Backend, config: ConfigStore):
        self.backend = backend
        self.config = config
        # launch rule: the session dry-run state starts from the stored default
        self.config.set("dry_run", bool(config["dry_run_default"]))
        self.registry: RegistryView | None = None
        self.policy = SafetyPolicy(user_excluded=list(config["excluded_paths"]))
        self.results: dict[str, ScanResult] = {}
        self.by_cleaner: dict[str, list[ScanResult]] = {}
        self.running: dict[str, bool] = {}
        self.selected: set[str] = set()
        self.seen_keys: set[str] = set()
        self.root_sizes: dict[str, int] = {}
        self.root_values: dict[str, Any] = {}
        self.scanning = False
        self.cleaning = False
        self.scanned_once = False
        self.helper_available = backend.helper_installed()
        self.last_trashed: list[tuple[str, str]] = []
        self.last_report: CleanReport | None = None
        self.last_plan: CleanPlan | None = None

    # ------------------------------------------------------------------ queries
    @property
    def dry_run(self) -> bool:
        return bool(self.config["dry_run"])

    def visible(self, r: ScanResult) -> bool:
        return ratings.visible(r, show_advanced=bool(self.config["show_advanced"]))

    def selected_results(self) -> list[ScanResult]:
        return [self.results[k] for k in sorted(self.selected)
                if k in self.results and self.visible(self.results[k])]

    def selected_size(self) -> int:
        return total_size(self.selected_results())

    def safe_keys(self) -> list[str]:
        """Rows *Select all Safe items* selects: Safe, selectable, and their app is not running."""
        return [k for k, r in self.results.items()
                if ratings.is_safe_choice(r, app_running=self.running.get(r.cleaner.id, False))]

    def settings(self) -> ScanSettings:
        return ScanSettings(config=self._config_snapshot(), helper_available=self.helper_available,
                            root_sizes=dict(self.root_sizes), root_values=dict(self.root_values))

    def _config_snapshot(self) -> dict[str, Any]:
        return {k: self.config[k] for k in self.config}

    # ---------------------------------------------------------------- selection
    def set_selected(self, keys: Iterable[str], value: bool) -> set[str]:
        """Select or clear *keys*; returns the ids of the cleaners whose rows changed."""
        touched: set[str] = set()
        for key in keys:
            r = self.results.get(key)
            if r is None:
                continue
            if value and (not r.selectable or not self.visible(r)):
                continue
            (self.selected.add if value else self.selected.discard)(key)
            touched.add(r.cleaner.id)
        return touched

    def drop_hidden_selection(self) -> None:
        """After *Show advanced items* is turned off, hidden rows must not stay selected."""
        for key in list(self.selected):
            r = self.results.get(key)
            if r is not None and not self.visible(r):
                self.selected.discard(key)

    # --------------------------------------------------------------------- scan
    def begin_scan(self) -> ScanSettings | None:
        """Start a scan; ``None`` while cleaning (scanning and cleaning never overlap)."""
        if self.cleaning or self.scanning:
            return None
        self.scanning = True
        return self.settings()

    def run_scan(self, settings: ScanSettings, cancel: threading.Event,
                 on_registry: Callable[[RegistryView], None], on_cleaner: OnCleaner,
                 progress: OnProgress, max_workers: int) -> None:
        """Worker side: load the registry with a fresh policy, then scan every cleaner."""
        policy = SafetyPolicy(user_excluded=list(settings.config["excluded_paths"]))
        reg = self.backend.load_registry(policy)
        on_registry(reg)
        self.backend.scan(reg, settings, cancel, on_cleaner, progress, max_workers)

    def apply_registry(self, reg: RegistryView) -> list[str]:
        """Adopt a freshly loaded registry; returns its load errors (skipped definitions)."""
        self.registry = reg
        self.policy = reg.policy
        return list(reg.errors)

    def apply_cleaner(self, c: CleanerDef, results: list[ScanResult], running: bool) -> None:
        old = self.by_cleaner.get(c.id, [])
        new_keys = {r.key for r in results}
        for r in old:
            if r.key not in new_keys:
                self.results.pop(r.key, None)
                self.selected.discard(r.key)
        self.by_cleaner[c.id] = results
        self.running[c.id] = running
        for r in results:
            self.results[r.key] = r
            if r.key not in self.seen_keys:
                self.seen_keys.add(r.key)
                if ratings.preselect(r, app_running=running):
                    self.selected.add(r.key)
            if not r.selectable:
                self.selected.discard(r.key)

    def finish_scan(self) -> None:
        self.scanning = False
        self.scanned_once = True

    def measure_root(self) -> tuple[dict[str, int], dict[str, Any]]:
        """Worker side; raises ``HelperError``."""
        return self.backend.measure_root()

    def apply_root_sizes(self, sizes: dict[str, int], values: dict[str, Any]) -> None:
        self.root_sizes = sizes
        self.root_values = values

    def run_rescan(self, cleaner_ids: set[str], settings: ScanSettings
                   ) -> Iterator[tuple[CleanerDef, list[ScanResult], bool]]:
        """Worker side: rescan only *cleaner_ids* (after a clean)."""
        if self.registry is None:
            return iter(())
        return self.backend.scan_cleaners(self.registry, cleaner_ids, settings)

    # ---------------------------------------------------------- guard and plan
    def running_conflicts(self, results: list[ScanResult]) -> list[tuple[str, str]]:
        """(key, label) of items whose app must be closed and is running. Never kills anything.

        The key is a row key for rows with their own running spec, else the cleaner id.
        """
        need: dict[str, tuple[str, RunningSpec]] = {}
        for r in results:
            if not r.requires_app_closed:
                continue
            if r.running is not None:
                need[r.key] = (r.label, r.running)
            else:
                need.setdefault(r.cleaner.id, (r.cleaner.label, r.cleaner.running))
        if not need:
            return []
        items = list(need.items())
        flags = self.backend.running([spec for _k, (_label, spec) in items])
        return [(k, label) for (k, (label, _spec)), on in zip(items, flags, strict=True) if on]

    def build_plan(self, skip: set[str], *, with_excludes: bool = True) -> CleanPlan:
        """Plan of the selection; the Preview builds it without the saved exclusions so unticked rows stay listed."""
        return planner.build_plan(self.selected_results(), dry_run=self.dry_run,
                                  excludes=self.config["preview_excludes"] if with_excludes else (),
                                  skip_cleaners=skip,
                                  user_file_method=self.config["user_file_method"])

    def save_preview_excludes(self, excluded: set[str]) -> None:
        self.config.set("preview_excludes", sorted(excluded))

    # -------------------------------------------------------------------- clean
    def begin_clean(self) -> bool:
        if self.cleaning or self.scanning:
            return False
        self.cleaning = True
        return True

    def allow_permanent(self, permanent: bool) -> bool:
        return permanent or self.config["user_file_method"] == "delete"

    def run_clean(self, plan: CleanPlan, policy: SafetyPolicy, *, allow_permanent: bool,
                  cancel: threading.Event, progress: Callable[[int, int, str], None],
                  on_item: Callable[[ItemResult], None]) -> CleanReport:
        """Worker side: run an already-confirmed plan."""
        return self.backend.clean(plan, policy, allow_permanent=allow_permanent, cancel=cancel,
                                  progress=progress, on_item=on_item)

    def finish_clean(self, report: CleanReport, plan: CleanPlan) -> set[str]:
        """Record the run; returns the cleaner ids to rescan (none after a dry run)."""
        self.cleaning = False
        if report.trashed:
            self.last_trashed = list(report.trashed)
        self.last_report = report
        self.last_plan = plan
        if report.dry_run:
            return set()
        return {i.result.cleaner.id for i in plan.items}

    @staticmethod
    def delete_instead_plan(entries: list[Entry]) -> CleanPlan:
        """Plan that permanently deletes items the Trash refused (some removable drives)."""
        opt = Option(id="finder.delete_fallback", label=_("Permanent delete"), description="",
                     rating="caution")
        c = CleanerDef(id="finder", label=_("Files that could not be trashed"), category="Finder",
                       options=[opt])
        res = ScanResult(key="trash-fallback", option=opt, cleaner=c, label=c.label,
                         size=sum(e.size for e in entries))
        for e in entries:
            e.action = "delete"
        return CleanPlan([PlanItem(res, entries, [], [])], dry_run=False)

    def undo_trash(self) -> UndoOutcome:
        out = UndoOutcome()
        for original, trashed in self.last_trashed:
            try:
                self.backend.restore(trashed)
                out.restored += 1
            except OSError as exc:
                out.errors.append(f"{original}: {exc}")
        self.last_trashed = []
        return out

    # -------------------------------------------------------------- preferences
    def preferences_changed(self) -> None:
        self.policy.user_excluded = list(self.config["excluded_paths"])
        self.policy.invalidate()
        self.drop_hidden_selection()
