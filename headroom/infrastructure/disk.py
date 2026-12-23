"""File-system capacity (statvfs)."""

from __future__ import annotations

import os


def disk_usage(path: str) -> tuple[int, int] | None:
    """(used, total) bytes for the filesystem holding *path*."""
    try:
        st = os.statvfs(path)
    except OSError:
        return None
    total = st.f_blocks * st.f_frsize
    free = st.f_bavail * st.f_frsize
    used = total - st.f_bfree * st.f_frsize
    return used, max(total, used + free)
