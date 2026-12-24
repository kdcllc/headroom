"""Update rules and data: version ordering, release parsing, check throttling (pure; ADR 0001 domain)."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any, Protocol, cast

# Shared-kernel import: the package root sits outside the layers (.importlinter), which deviates from
# the wording of ADR 0001 § Allowed dependencies.
from .. import __version__
from ..i18n import N_, MsgMixin

REPO = "kdcllc/headroom"
LATEST_API_URL = "https://api.github.com/repos/kdcllc/headroom/releases/latest"
RELEASES_PAGE_URL = "https://github.com/kdcllc/headroom/releases/latest"
LATEST_DEB_NAME = "headroom_latest_all.deb"
SUMS_NAME = "SHA256SUMS"
DEB_NAME_RE = re.compile(r"^headroom_([0-9][0-9A-Za-z.+~-]*)_all\.deb$")
CHECK_INTERVAL = 86400
MAX_RESPONSE_BYTES = 1_048_576
TIMEOUT = 10
MAX_NOTES_CHARS = 4000
ENV_DISABLE = "HEADROOM_UPDATE_CHECK"


class SettingsView(Protocol):
    """Read-only view of user settings; ConfigStore, Config and a plain dict all satisfy it."""

    def __getitem__(self, key: str, /) -> Any: ...


_URL_PREFIX = "https://github.com/kdcllc/headroom/releases/"


class UpdateError(MsgMixin, Exception):
    """``str()`` is translated; ``.english`` is the untranslated text (logs)."""


class UpdateOffline(UpdateError):
    def __init__(self, template: str = N_("can't reach GitHub"), **params: object) -> None:
        super().__init__(template, **params)


class UpdateRateLimited(UpdateError):
    def __init__(
        self, template: str = N_("GitHub is rate-limiting update checks; try again later"), **params: object
    ) -> None:
        super().__init__(template, **params)


class UpdateBadResponse(UpdateError):
    def __init__(self, template: str = N_("GitHub returned an unexpected response"), **params: object) -> None:
        super().__init__(template, **params)


@dataclass(frozen=True)
class ReleaseInfo:
    version: str
    tag: str
    html_url: str
    notes: str
    published_at: str


def _order(c: str) -> int:
    if c == "~":
        return -1
    if c == "":
        return 0
    if c.isalpha():
        return ord(c)
    return ord(c) + 256


def _cmp_part(a: str, b: str) -> int:
    """dpkg verrevcmp for one upstream or revision string."""
    i = j = 0
    while i < len(a) or j < len(b):
        while (i < len(a) and not a[i].isdigit()) or (j < len(b) and not b[j].isdigit()):
            ca = _order(a[i]) if i < len(a) and not a[i].isdigit() else 0
            cb = _order(b[j]) if j < len(b) and not b[j].isdigit() else 0
            if ca != cb:
                return -1 if ca < cb else 1
            i += 1
            j += 1
        si = i
        while i < len(a) and a[i].isdigit():
            i += 1
        sj = j
        while j < len(b) and b[j].isdigit():
            j += 1
        na = int(a[si:i] or 0)
        nb = int(b[sj:j] or 0)
        if na != nb:
            return -1 if na < nb else 1
    return 0


def _split(v: str) -> tuple[int, str, str]:
    epoch = 0
    if ":" in v:
        e, v = v.split(":", 1)
        epoch = int(e) if e.isdigit() else 0
    upstream, revision = v, ""
    if "-" in v:
        upstream, revision = v.rsplit("-", 1)
    return epoch, upstream, revision


def compare_versions(a: str, b: str) -> int:
    """Debian (dpkg) version ordering: -1, 0 or 1."""
    ea, ua, ra = _split(a)
    eb, ub, rb = _split(b)
    if ea != eb:
        return -1 if ea < eb else 1
    return _cmp_part(ua, ub) or _cmp_part(ra, rb)


def parse_release(data: Any) -> ReleaseInfo:
    if not isinstance(data, dict):
        raise UpdateBadResponse()
    obj = cast("dict[str, Any]", data)
    if obj.get("draft") or obj.get("prerelease"):
        raise UpdateBadResponse()
    assets = obj.get("assets")
    if not isinstance(assets, list):
        raise UpdateBadResponse()
    items = cast("list[Any]", assets)
    if not all(isinstance(a, dict) and isinstance(cast("dict[str, Any]", a).get("name"), str) for a in items):
        raise UpdateBadResponse()
    names = [cast("dict[str, str]", a)["name"] for a in items]
    versions = [m.group(1) for n in names if n != LATEST_DEB_NAME and (m := DEB_NAME_RE.fullmatch(n))]
    if len(versions) != 1 or LATEST_DEB_NAME not in names or SUMS_NAME not in names:
        raise UpdateBadResponse()
    url, tag = obj.get("html_url"), obj.get("tag_name")
    if not isinstance(url, str) or not url.startswith(_URL_PREFIX) or not isinstance(tag, str):
        raise UpdateBadResponse()
    body, published = obj.get("body"), obj.get("published_at")
    return ReleaseInfo(
        version=versions[0],
        tag=tag,
        html_url=url,
        notes=(body if isinstance(body, str) else "")[:MAX_NOTES_CHARS],
        published_at=published if isinstance(published, str) else "",
    )


def is_newer(release: ReleaseInfo, installed: str = __version__) -> bool:
    return compare_versions(release.version, installed) > 0


def checks_enabled(config: SettingsView) -> bool:
    return os.environ.get(ENV_DISABLE) != "0" and bool(config["auto_update_check"])


def due(config: SettingsView, now: float) -> bool:
    if not checks_enabled(config):
        return False
    last = config["last_update_check"]
    return now - last >= CHECK_INTERVAL or last > now
