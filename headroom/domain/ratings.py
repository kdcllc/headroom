"""Selection rules that follow from an item's rating (pure).

- Safe items whose app is not running are pre-selected after a scan; Caution and Advanced never are.
- Advanced items are hidden unless *Show advanced items* is on.
"""

from __future__ import annotations

from .models import ScanResult


def visible(r: ScanResult, *, show_advanced: bool) -> bool:
    return show_advanced or r.rating != "advanced"


def is_safe_choice(r: ScanResult, *, app_running: bool) -> bool:
    """What *Select all Safe items* picks: Safe, selectable, and neither its app nor the row is running."""
    return r.rating == "safe" and r.selectable and not app_running and not r.running_now


def preselect(r: ScanResult, *, app_running: bool) -> bool:
    """Pre-selected the first time a scan reports the row: a Safe choice whose size is known."""
    return is_safe_choice(r, app_running=app_running) and r.size_known
