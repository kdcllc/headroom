"""Turn selected scan results into a CleanPlan; preview rows and export."""

from __future__ import annotations

import csv
import io
import os
from collections.abc import Iterable
from dataclasses import dataclass, replace

from . import paths
from .command_specs import COMMANDS, render_args
from .models import CleanPlan, Entry, PlanItem, ScanResult

PREVIEW_LIMIT = 5000


def is_user_content(r: ScanResult, e: Entry) -> bool:
    """Entries of the finder pages (Downloads, large files, project junk) or under Downloads."""
    if r.cleaner.category == "Finder":
        return True
    dl = paths.downloads_dir()
    return e.path == dl or e.path.startswith(dl.rstrip("/") + "/")


def build_plan(
    results: Iterable[ScanResult],
    *,
    dry_run: bool,
    excludes: Iterable[str] = (),
    skip_cleaners: Iterable[str] = (),
    user_file_method: str = "trash",
    permanent: bool = False,
) -> CleanPlan:
    """Plan for the given (selected) results.

    *excludes*: paths the user unticked in the preview. *skip_cleaners*:
    cleaner ids (or row keys of rows with their own app spec) whose app is
    running and the user chose "Skip". User-content entries are trashed unless
    *permanent* (an explicit, confirmed per-action delete) or *user_file_method*
    is ``"delete"``.
    """
    to_trash = not (permanent or user_file_method == "delete")
    ex = {os.path.abspath(p) for p in excludes}
    skip = set(skip_cleaners)
    items: list[PlanItem] = []
    for r in results:
        if not r.selectable:
            continue
        if r.requires_app_closed and (r.cleaner.id in skip or r.key in skip):
            continue
        cmds = [list(a) for a in r.commands]
        spec = COMMANDS.get(r.option.command or "")
        entries: list[Entry]
        if spec is not None and spec.entry_re and cmds:
            # per-entry command: the rendered argv of each kept entry; the entry stays in the
            # plan item so the deleter can re-validate it, but it is never deleted
            entries = [e for e in r.entries if os.path.abspath(e.path) not in ex and not e.report_only]
            try:
                cmds = [[cmds[0][0], *render_args(spec, e.ref)] for e in entries]
            except ValueError:
                continue
        elif cmds and not _then_delete(r):
            entries = []
        else:
            entries = [
                replace(e, action="trash") if to_trash and e.action == "delete" and is_user_content(r, e) else e
                for e in r.entries
                if os.path.abspath(e.path) not in ex
            ]
        if not (entries or cmds or r.root_actions):
            continue
        items.append(PlanItem(result=r, entries=entries, commands=cmds, root_actions=[dict(a) for a in r.root_actions]))
    return CleanPlan(items=items, dry_run=dry_run)


def _then_delete(r: ScanResult) -> bool:
    spec = COMMANDS.get(r.option.command or "")
    return bool(spec and spec.then_delete)


@dataclass
class PreviewRow:
    group: str  # option label
    key: str
    kind: str  # file | dir | link | command | root
    path: str  # path, argv or action description
    size: int
    mtime: float
    rating: str


def preview_rows(plan: CleanPlan) -> list[PreviewRow]:
    rows: list[PreviewRow] = []
    for it in plan.items:
        r = it.result
        group = f"{r.cleaner.label} › {r.label}"
        for argv in it.commands:
            rows.append(PreviewRow(group, r.key, "command", " ".join(argv), r.size, 0, r.rating))
        for a in it.root_actions:
            params = " ".join(f"{k}={v}" for k, v in a.items() if k != "id")
            rows.append(PreviewRow(group, r.key, "root", f"[root] {a['id']} {params}".strip(), r.size, 0, r.rating))
        for e in it.entries:
            if e.action == "command":
                continue  # shown through its command row above
            rows.append(
                PreviewRow(
                    group, r.key, e.kind if e.action == "delete" else e.action, e.path, e.size, e.mtime, r.rating
                )
            )
    return rows


def export_text(plan: CleanPlan) -> str:
    """Exact list of what Clean will act on (one row per path/command)."""
    buf = io.StringIO()
    w = csv.writer(buf, delimiter="\t", lineterminator="\n")
    w.writerow(["option", "kind", "path_or_command", "bytes"])
    for row in preview_rows(plan):
        w.writerow([row.key, row.kind, row.path, row.size])
    return buf.getvalue()
