"""Ports: what the application layer needs from the system (ADR 0001).

The infrastructure layer implements these (``infrastructure.backend.SystemBackend``); tests pass
fakes. Only domain types and plain data cross a port.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from ..domain.models import CleanerDef, CleanPlan, CleanReport, ItemResult, RunningSpec, ScanResult
from ..domain.paths import SafetyPolicy
from ..domain.updates import ReleaseInfo

OnCleaner = Callable[[CleanerDef, list[ScanResult], bool], None]
OnProgress = Callable[[str, int, int], None]


class RegistryView(Protocol):
    """The loaded cleaner registry, as the application sees it."""

    @property
    def policy(self) -> SafetyPolicy: ...

    @property
    def errors(self) -> list[str]: ...

    @property
    def cleaners(self) -> list[CleanerDef]: ...


class ConfigStore(Protocol):
    """User settings: read like a mapping, written key by key, saved explicitly."""

    def __getitem__(self, key: str, /) -> Any: ...

    def __iter__(self) -> Iterator[str]: ...

    def set(self, key: str, value: Any) -> None: ...

    def save(self) -> None: ...


@dataclass(frozen=True)
class ScanSettings:
    """A snapshot taken on the main thread and handed to a worker."""

    config: Mapping[str, Any]
    helper_available: bool
    root_sizes: Mapping[str, int] = field(default_factory=lambda: {})
    root_values: Mapping[str, Any] = field(default_factory=lambda: {})


class Backend(Protocol):
    """Everything that touches the machine: files, processes, tools and the root helper."""

    def helper_installed(self) -> bool: ...

    def load_registry(self, policy: SafetyPolicy) -> RegistryView: ...

    def scan(
        self,
        registry: RegistryView,
        settings: ScanSettings,
        cancel: threading.Event,
        on_cleaner: OnCleaner,
        progress: OnProgress,
        max_workers: int,
    ) -> None: ...

    def scan_cleaners(
        self, registry: RegistryView, cleaner_ids: set[str], settings: ScanSettings
    ) -> Iterator[tuple[CleanerDef, list[ScanResult], bool]]: ...

    def measure_root(self) -> tuple[dict[str, int], dict[str, Any]]:
        """Sizes of root-only items; raises ``domain.errors.HelperError``."""
        ...

    def running(self, specs: list[RunningSpec]) -> list[bool]:
        """Which of *specs* match a running process (one process snapshot for all)."""
        ...

    def clean(
        self,
        plan: CleanPlan,
        policy: SafetyPolicy,
        *,
        allow_permanent: bool,
        cancel: threading.Event,
        progress: Callable[[int, int, str], None],
        on_item: Callable[[ItemResult], None],
    ) -> CleanReport: ...

    def restore(self, trashed_path: str) -> None:
        """Put one trashed item back; raises ``OSError``."""
        ...


class UpdateSource(Protocol):
    """Where releases come from and how one is installed."""

    def fetch_latest(self) -> ReleaseInfo:
        """The latest published release; raises ``domain.updates.UpdateError``."""
        ...

    def can_self_install(self) -> bool: ...

    def install(self) -> dict[str, Any]:
        """Install the latest release via the root helper; returns its ``self.update`` result."""
        ...
