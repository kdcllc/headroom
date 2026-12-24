"""The update-check use case (ADR 0001 application layer)."""

from __future__ import annotations

from ..domain.updates import ReleaseInfo, due, is_newer
from .ports import ConfigStore, UpdateSource


def check(config: ConfigStore, now: float, source: UpdateSource, *, manual: bool = False) -> ReleaseInfo | None:
    """Return a newer release worth announcing, else None. Raises ``UpdateError`` on fetch failure.

    Automatic checks are throttled and honour the skipped version; manual ones do neither.
    Never saves: the caller decides when to persist.
    """
    if not manual and not due(config, now):
        return None
    config.set("last_update_check", int(now))  # before fetching: a failure still waits a day
    release = source.fetch_latest()
    if is_newer(release) and (manual or release.version != config["skipped_version"]):
        return release
    return None
