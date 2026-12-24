"""GitHub Releases, dpkg and root-helper adapter behind the ``UpdateSource`` port."""

from __future__ import annotations

import http.client
import json
import subprocess
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from .. import __version__
from ..domain.updates import (
    LATEST_API_URL,
    MAX_RESPONSE_BYTES,
    TIMEOUT,
    ReleaseInfo,
    UpdateBadResponse,
    UpdateOffline,
    UpdateRateLimited,
    parse_release,
)
from . import privileged


class GitHubUpdateSource:
    def __init__(
        self,
        urlopen: Callable[..., Any] = urllib.request.urlopen,
        run: Callable[..., Any] = subprocess.run,
        helper_ok: Callable[[], bool] = privileged.helper_installed,
    ) -> None:
        self._urlopen = urlopen
        self._run = run
        self._helper_ok = helper_ok

    def fetch_latest(self) -> ReleaseInfo:
        req = urllib.request.Request(
            LATEST_API_URL,
            headers={"Accept": "application/vnd.github+json", "User-Agent": f"Headroom/{__version__}"},
            method="GET",
        )
        try:
            with self._urlopen(req, timeout=TIMEOUT) as resp:
                raw = resp.read(MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as exc:
            if exc.code in (403, 429):
                raise UpdateRateLimited() from exc
            raise UpdateBadResponse() from exc
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
            raise UpdateOffline() from exc
        if len(raw) > MAX_RESPONSE_BYTES:
            raise UpdateBadResponse()
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError) as exc:  # UnicodeDecodeError and JSONDecodeError are ValueErrors
            raise UpdateBadResponse() from exc
        return parse_release(data)

    def installed_dpkg_version(self) -> str | None:
        try:
            proc = self._run(
                ["dpkg-query", "-W", "-f=${Version}", "headroom"],
                shell=False,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        out = (proc.stdout or "").strip()
        return out if proc.returncode == 0 and out else None

    def can_self_install(self) -> bool:
        return bool(self._helper_ok()) and self.installed_dpkg_version() == __version__

    def install(self) -> dict[str, Any]:
        return privileged.run_self_update()
