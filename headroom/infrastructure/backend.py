"""SystemBackend: the application's Backend port implemented on the real machine (ADR 0001).

Calls go through module attributes (``scanner.scan``, ``procs.iter_procs``) so tests can patch them.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from typing import Any

from ..application.ports import OnCleaner, OnProgress, RegistryView, ScanSettings
from ..domain.models import CleanerDef, CleanPlan, CleanReport, ItemResult, RunningSpec, ScanResult
from ..domain.paths import SafetyPolicy
from . import privileged, procs, registry, scanner, trash
from .deleter import Deleter
from .log import CleanLog


def _registry(view: RegistryView) -> registry.Registry:
    if not isinstance(view, registry.Registry):
        raise TypeError(f"SystemBackend needs a registry it loaded, got {type(view).__name__}")
    return view


class SystemBackend:
    def helper_installed(self) -> bool:
        return privileged.helper_installed()

    def load_registry(self, policy: SafetyPolicy) -> RegistryView:
        return registry.load_registry(policy=policy, resolve_tools=True)

    def _context(self, reg: registry.Registry, settings: ScanSettings, **extra: Any) -> scanner.ScanContext:
        return scanner.ScanContext(policy=reg.policy, config=dict(settings.config),
                                   helper_available=settings.helper_available,
                                   root_sizes=dict(settings.root_sizes),
                                   root_values=dict(settings.root_values), **extra)

    def scan(self, registry: RegistryView, settings: ScanSettings, cancel: threading.Event,
             on_cleaner: OnCleaner, progress: OnProgress, max_workers: int) -> None:
        reg = _registry(registry)
        scanner.scan(reg, self._context(reg, settings, cancel=cancel), on_cleaner=on_cleaner,
                     progress=progress, max_workers=max_workers)

    def scan_cleaners(self, registry: RegistryView, cleaner_ids: set[str],
                      settings: ScanSettings) -> Iterator[tuple[CleanerDef, list[ScanResult], bool]]:
        reg = _registry(registry)
        ctx = self._context(reg, settings, known_dirs=reg.known_static_dirs())
        run = scanner.running_map(reg)
        for c in reg.cleaners:
            if c.id not in cleaner_ids:
                continue
            results: list[ScanResult] = []
            for o in c.options:
                try:
                    results.extend(scanner.scan_option(o, c, ctx))
                except Exception:  # one broken option must not hide the cleaner's other rows
                    pass
            yield c, results, run.get(c.id, False)

    def measure_root(self) -> tuple[dict[str, int], dict[str, Any]]:
        return privileged.scan_all()

    def running(self, specs: list[RunningSpec]) -> list[bool]:
        proc_list = list(procs.iter_procs())  # is_running filters by user per spec
        return [procs.is_running(spec, procs=proc_list) for spec in specs]

    def clean(self, plan: CleanPlan, policy: SafetyPolicy, *, allow_permanent: bool,
              cancel: threading.Event, progress: Callable[[int, int, str], None],
              on_item: Callable[[ItemResult], None]) -> CleanReport:
        log = CleanLog()
        try:
            d = Deleter(policy, dry_run=plan.dry_run, log=log, cancel=cancel,
                        allow_permanent=allow_permanent, progress=progress)
            return d.run(plan, on_item=on_item)
        finally:
            log.close()

    def restore(self, trashed_path: str) -> None:
        trash.restore(trashed_path)
