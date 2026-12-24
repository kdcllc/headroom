"""Read-only scanning: du-style sizing and target expansion.

Sizes are real disk usage (``st_blocks * 512`` from ``lstat``), de-duplicated
by ``(st_dev, st_ino)``. Symlinks are never followed and other filesystems
are never entered.
"""

from __future__ import annotations

import fnmatch
import os
import stat
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from ..domain import paths
from ..domain.models import CleanerDef, Entry, Option, ScanResult, Target
from ..i18n import N_, _
from . import commands, procs, selectors
from .registry import Registry

MAX_WORKERS = 4


class Cancelled(Exception):
    pass


@dataclass
class Usage:
    disk: int = 0
    apparent: int = 0
    count: int = 0
    newest: float = 0.0
    errors: int = 0


def du(
    path: str,
    *,
    seen: set[tuple[int, int]] | None = None,
    dev: int | None = None,
    cancel: threading.Event | None = None,
    keep: Callable[[str], bool] | None = None,
) -> Usage:
    """Disk usage of *path* (file or tree). Never follows symlinks or crosses devices.

    Entries for which *keep(path)* is true (protected descendants) are not counted."""
    u = Usage()
    seen = seen if seen is not None else set()
    try:
        st = os.lstat(path)
    except OSError:
        u.errors += 1
        return u
    if dev is None:
        dev = st.st_dev
    if st.st_dev != dev:
        return u
    _account(u, st, seen)
    if not stat.S_ISDIR(st.st_mode):
        return u
    stack = [path]
    n = 0
    while stack:
        current = stack.pop()
        try:
            it = os.scandir(current)
        except OSError:
            u.errors += 1
            continue
        with it:
            for e in it:
                n += 1
                if cancel is not None and n % 512 == 0 and cancel.is_set():
                    raise Cancelled()
                try:
                    est = e.stat(follow_symlinks=False)
                except OSError:
                    u.errors += 1
                    continue
                if est.st_dev != dev:
                    continue  # mount point below us: don't cross
                if keep is not None and keep(e.path):
                    continue  # protected: the deleter keeps it, so it is not reclaimable
                _account(u, est, seen)
                if stat.S_ISDIR(est.st_mode):
                    stack.append(e.path)
    return u


def _account(u: Usage, st: os.stat_result, seen: set[tuple[int, int]]) -> None:
    key = (st.st_dev, st.st_ino)
    u.newest = max(u.newest, st.st_mtime)
    if key in seen:
        return
    seen.add(key)
    u.disk += st.st_blocks * 512
    u.apparent += st.st_size
    if not stat.S_ISDIR(st.st_mode):
        u.count += 1


# --------------------------------------------------------------------------
# glob without following symlinks
# --------------------------------------------------------------------------


def _match(name: str, pat: str) -> bool:
    if name.startswith(".") and not pat.startswith("."):
        return False
    return fnmatch.fnmatchcase(name, pat)


def safe_glob(pattern: str, policy: paths.SafetyPolicy | None = None) -> list[str]:
    """Expand a glob pattern without following symlinks for wildcard parts.

    Literal components may be symlinks (``~/snap/x/current``) only when they
    resolve inside the same allow root; the result then uses the resolved path.
    ``**`` matches zero or more directories.
    """
    if not os.path.isabs(pattern):
        return []
    parts = [p for p in pattern.split("/") if p]
    results: list[str] = []

    def walk(base: str, idx: int) -> None:
        if idx == len(parts):
            results.append(base)
            return
        part = parts[idx]
        if part == "**":
            walk(base, idx + 1)
            try:
                with os.scandir(base) as it:
                    for e in it:
                        if e.is_dir(follow_symlinks=False):
                            walk(e.path, idx)
            except OSError:
                pass
            return
        if not paths.has_glob(part):
            nxt = os.path.join(base, part)
            try:
                st = os.lstat(nxt)
            except OSError:
                return
            if stat.S_ISLNK(st.st_mode):
                if idx == len(parts) - 1:
                    results.append(nxt)  # final component: caller decides (refused)
                    return
                if policy is None:
                    return
                real = os.path.realpath(nxt)
                root = policy.root_for(nxt)
                if root is None or not paths.is_within(real, root) or policy.is_denied(real):
                    return
                walk(real, idx + 1)
                return
            walk(nxt, idx + 1)
            return
        try:
            with os.scandir(base) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            return
        last = idx == len(parts) - 1
        for e in entries:
            if not _match(e.name, part):
                continue
            if last:
                results.append(e.path)
            elif e.is_dir(follow_symlinks=False):
                walk(e.path, idx + 1)

    walk("/", 0)
    return list(dict.fromkeys(results))


# --------------------------------------------------------------------------
# scanning options
# --------------------------------------------------------------------------


@dataclass
class ScanContext:
    policy: paths.SafetyPolicy
    config: dict[str, Any] = field(default_factory=dict)
    cancel: threading.Event = field(default_factory=threading.Event)
    helper_available: bool = False
    known_dirs: set[str] = field(default_factory=set)
    now: float = field(default_factory=time.time)
    run_probes: bool = True
    root_sizes: dict[str, int] = field(default_factory=dict)  # from helper --scan
    root_values: dict[str, Any] = field(default_factory=dict)  # non-size values, same scan
    gate_cache: dict[str, str | None] = field(default_factory=dict)  # version gates, per scan


def _excluded(path: str, base: str, patterns: Iterable[str]) -> bool:
    name = os.path.basename(path)
    rel = os.path.relpath(path, base)
    return any(fnmatch.fnmatchcase(name, p) or fnmatch.fnmatchcase(rel, p) for p in patterns)


def _children(d: str) -> list[str]:
    try:
        with os.scandir(d) as it:
            return sorted(e.path for e in it)
    except OSError:
        return []


def _resolve_base(path: str, policy: paths.SafetyPolicy) -> str | None:
    """A matched target directory/file, accepted only if it is safe.

    A target that is itself a symlink is refused (we would otherwise clean
    wherever it points).
    """
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if stat.S_ISLNK(st.st_mode):
        return None
    if policy.is_denied(path) and not path.endswith("state.vscdb.backup"):
        return None
    if policy.root_for(path) is None and not policy.check(path):
        return None
    return paths.resolved_candidate(path)


def collect_target(target: Target, option: Option, ctx: ScanContext) -> list[Entry]:
    """Expand one target into sized entries."""
    policy = ctx.policy
    action = {"trash": "trash", "truncate": "truncate", "reset_xbel": "reset_xbel"}.get(option.method, "delete")
    groups: list[tuple[str, list[str], str]] = []  # (base dir, candidate paths, group name)
    for match in safe_glob(target.path, policy):
        base = _resolve_base(match, policy)
        if base is None:
            continue
        if target.mode == "contents":
            try:
                if not stat.S_ISDIR(os.lstat(base).st_mode):
                    continue
            except OSError:
                continue
            groups.append((base, _children(base), _group_name(target.path, match, False)))
        else:
            groups.append((os.path.dirname(base), [base], _group_name(target.path, os.path.dirname(match), True)))

    env = selectors.SelectorEnv(ctx.config, now=ctx.now)
    guard = policy.protected_below()
    entries: list[Entry] = []
    # keep_newest_n counts per base directory for ``contents`` targets and across
    # all matches of the target for glob/dir/file targets (one group per match
    # would otherwise leave nothing to offer)
    pooled = target.mode != "contents"
    pool: list[Entry] = []
    for base, cands, gname in groups:
        cands = [c for c in cands if not _excluded(c, base, target.exclude)]
        if option.exclude_known:
            cands = [c for c in cands if os.path.realpath(c) not in ctx.known_dirs]
        if target.selector in selectors.COMMAND_SELECTORS:
            entries.extend(_command_entries(target, cands, env, ctx, guard))
            continue
        labelled: list[tuple[str, str | None]]
        if target.selector:
            labelled = selectors.SELECTORS[target.selector](cands, target.selector_args, env)
        else:
            labelled = [(c, None) for c in cands]
        group: list[Entry] = []
        for path, label in labelled:
            if ctx.cancel.is_set():
                raise Cancelled()
            verdict = policy.check(path)
            if not verdict:
                continue
            try:
                st = os.lstat(path)
            except OSError:
                continue
            if target.mode == "dir" and not stat.S_ISDIR(st.st_mode):
                continue
            if target.mode in ("file", "truncate") and not stat.S_ISREG(st.st_mode):
                continue
            if target.mode == "truncate" and st.st_size == 0:
                continue  # already empty
            kind = (
                "link"
                if stat.S_ISLNK(st.st_mode)
                else "dir"
                if stat.S_ISDIR(st.st_mode)
                else "file"
                if stat.S_ISREG(st.st_mode)
                else "other"
            )
            if kind == "other":
                continue  # sockets, fifos, devices are never touched
            u = du(path, cancel=ctx.cancel, keep=guard)
            e_action = "truncate" if target.mode == "truncate" else action
            companions = []
            if target.companions:
                info = os.path.join(
                    os.path.dirname(os.path.dirname(path)), "info", os.path.basename(path) + ".trashinfo"
                )
                if os.path.lexists(info):
                    companions.append(info)
            group.append(
                Entry(
                    path=path,
                    root=policy.root_for(path) or os.path.dirname(path),
                    kind=kind,
                    size=u.disk,
                    apparent=u.apparent,
                    count=max(u.count, 1),
                    mtime=u.newest or st.st_mtime,
                    action=e_action,
                    label=label,
                    group=gname,
                    companions=companions,
                    dev=st.st_dev,
                    ino=st.st_ino,
                )
            )
        if target.min_age_days is not None:
            days = target.min_age_days
            if isinstance(days, str) and days.startswith("$"):
                days = ctx.config.get(days[1:], 90)
            cutoff = ctx.now - float(days) * 86400
            group = [e for e in group if e.mtime < cutoff]
        if pooled:
            pool.extend(group)
            continue
        if target.keep_newest_n:
            group = _drop_newest(group, int(target.keep_newest_n))
        entries.extend(group)
    if pooled:
        if target.keep_newest_n:
            pool = _drop_newest(pool, int(target.keep_newest_n))
        entries.extend(pool)
    return entries


def _command_entries(
    target: Target, cands: list[str], env: selectors.SelectorEnv, ctx: ScanContext, guard: Callable[[str], bool]
) -> list[Entry]:
    """Entries of a per-entry command selector: acted on only by their command, never deleted."""
    out: list[Entry] = []
    for info in selectors.COMMAND_SELECTORS[target.selector or ""](cands, target.selector_args, env):
        if ctx.cancel.is_set():
            raise Cancelled()
        if not ctx.policy.check(info.path):
            continue
        try:
            st = os.lstat(info.path)
        except OSError:
            continue
        kind = (
            "link"
            if stat.S_ISLNK(st.st_mode)
            else "dir"
            if stat.S_ISDIR(st.st_mode)
            else "file"
            if stat.S_ISREG(st.st_mode)
            else "other"
        )
        if kind in ("link", "other"):
            continue
        size, apparent, count, mtime = info.size, info.apparent, info.count, info.mtime
        if size is None:
            u = du(info.path, cancel=ctx.cancel, keep=guard)
            size, apparent, count, mtime = u.disk, u.apparent, max(u.count, 1), u.newest
        out.append(
            Entry(
                path=info.path,
                root=ctx.policy.root_for(info.path) or os.path.dirname(info.path),
                kind=kind,
                size=size,
                apparent=apparent,
                count=count,
                mtime=mtime or st.st_mtime,
                action="command",
                label=info.label,
                group=None,
                dev=st.st_dev,
                ino=st.st_ino,
                ref=info.ref,
                cwd=info.cwd,
                report_only=info.report_only,
            )
        )
    return out


def _entry_command_rows(
    option: Option, cleaner: CleanerDef, entries: list[Entry], ctx: ScanContext
) -> list[ScanResult]:
    """One row per entry of a per-entry command option (ollama.rm, rustup, bazel)."""
    spec = commands.COMMANDS[option.command or ""]
    gate = commands.gate_failure(spec.gate, ctx.gate_cache)
    rows: list[ScanResult] = []
    for e in sorted(entries, key=lambda x: x.path):
        name = os.path.basename(e.ref or e.path) if spec.entry_kind == "path" else (e.ref or "")
        row = ScanResult(
            key=f"{option.id}:{name}",
            option=option,
            cleaner=cleaner,
            label=e.label or name,
            entries=[e],
            size=e.size,
            apparent=e.apparent,
            count=e.count,
            mtime=e.mtime,
            detail=e.path,
        )
        if e.report_only:
            row.report_only = True
        elif gate:
            row.unavailable = gate
        else:
            try:
                argv = commands.resolve(option.command or "", e.ref, ctx.gate_cache)
            except ValueError:
                continue
            if argv:
                row.commands = [argv]
            else:
                row.unavailable = _("needs {tool}").format(tool=spec.tools[0])
        rows.append(row)
    return rows


def _drop_newest(group: list[Entry], n: int) -> list[Entry]:
    """Everything but the *n* newest entries (ties broken by path, deterministic)."""
    return sorted(group, key=lambda e: (e.mtime, e.path), reverse=True)[n:]


def _group_name(pattern: str, base: str, parent: bool) -> str:
    """The part of a matched base path that the glob's wildcard segments matched.

    ``~/.var/app/*/cache`` matched at ``.../app/org.mozilla.firefox/cache`` gives
    ``org.mozilla.firefox``. With *parent* the last pattern segment is dropped
    (dir/file/glob targets group by the parent of the match). A pattern without
    a wildcard segment, or one that cannot be aligned with the path (``**``,
    resolved symlinks), falls back to the base directory's own name.
    """
    pparts = [p for p in pattern.split("/") if p]
    if parent:
        pparts = pparts[:-1]
    bparts = [p for p in base.split("/") if p]
    if len(pparts) == len(bparts):
        names = [b for p, b in zip(pparts, bparts, strict=True) if paths.has_glob(p)]
        if names:
            return "/".join(names)
    return os.path.basename(base.rstrip("/")) or base


def _dedupe(entries: list[Entry]) -> list[Entry]:
    seen = set()
    out = []
    for e in entries:
        key = paths.resolved_candidate(e.path)
        if key not in seen:
            seen.add(key)
            out.append(e)
    return out


def _resolve_params(action: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    out = {"id": action["id"]}
    for k, v in (action.get("params") or {}).items():
        if isinstance(v, str) and v.startswith("$"):
            v = config.get(v[1:])
        if v is not None:
            out[k] = v
    return out


def scan_option(option: Option, cleaner: CleanerDef, ctx: ScanContext) -> list[ScanResult]:
    entries: list[Entry] = []
    for t in option.targets:
        entries.extend(collect_target(t, option, ctx))
    entries = _dedupe(entries)

    base = ScanResult(key=option.id, option=option, cleaner=cleaner, label=option.label)
    spec = commands.COMMANDS.get(option.command or "")
    if spec is not None and spec.entry_re:
        return _entry_command_rows(option, cleaner, entries, ctx)
    # unprivileged tool command preferred when the tool is installed
    gate = commands.gate_failure(spec.gate, ctx.gate_cache) if spec is not None else None
    if option.command and gate:
        # fail closed: a gated option whose gate fails or is unknown has no command and
        # no root fallback either
        base.unavailable = gate
    elif option.command:
        argv = (
            commands.resolve(option.command, gate_cache=ctx.gate_cache)
            if spec and spec.gate
            else commands.resolve(option.command)
        )
        if argv:
            base.commands = [argv]
        elif option.root_fallback:
            if ctx.helper_available:
                base.root_actions = [_resolve_params(option.root_fallback, ctx.config)]
            else:
                base.unavailable = _(HELPER_MISSING)
        elif option.command_only or not entries:
            base.unavailable = _("{tool} is not installed").format(tool=commands.COMMANDS[option.command].tools[0])
    if option.root_action:
        base.root_actions = [_resolve_params(option.root_action, ctx.config)]
        if not ctx.helper_available:
            base.unavailable = _(HELPER_MISSING)

    if option.root or option.probe or option.probe_paths:
        _size_probe(base, option, ctx)
        base.detail = base.detail or _root_value_detail(option, ctx)
        if option.targets:
            base.entries = entries
        if option.report_only:
            return [base] if (base.size or not base.size_known or base.detail) else []
        return [base] if (base.size or not base.size_known or base.root_actions or base.commands) else []

    if option.split:
        return _split_rows(option, cleaner, entries)

    base.entries = entries
    base.size = sum(e.size for e in entries)
    base.apparent = sum(e.apparent for e in entries)
    base.count = sum(e.count for e in entries)
    base.mtime = max((e.mtime for e in entries), default=0.0)
    if len(entries) == 1 and entries[0].label:
        base.detail = entries[0].label
    if not entries and not (option.report_only and base.size):
        return []
    return [base]


def _prune_nested(entries: list[Entry]) -> list[Entry]:
    """Drop every entry that is a proper ancestor of another entry (keep the deepest).

    An ancestor entry would delete the descendant's data and count its bytes
    twice; the descendant keeps its own row, so each path is sized exactly once.
    """
    all_paths = sorted({e.path for e in entries})
    ancestors = {p for p in all_paths if any(q.startswith(p.rstrip("/") + "/") for q in all_paths)}
    return [e for e in entries if e.path not in ancestors]


def _disambiguate(rows: list[tuple[str, str, list[Entry]]]) -> list[tuple[str, str]]:
    """Unique ``(key suffix, label)`` per ``(name, label, entries)`` row, in input order.

    Rows must arrive path-sorted. A name shared by several rows is first
    extended with ``@<segment>``: the nearest ancestor directory name of the
    row's first entry that differs between those rows (the parent name when
    none differs). Whatever still collides then gets ``#2``, ``#3``... in path
    order. The result does not depend on scan order and no row is dropped.
    """
    names = [name for name, _label, _entries in rows]
    out = [(name, label) for name, label, _entries in rows]
    for name in {n for n in names if names.count(n) > 1}:
        idx = [i for i, n in enumerate(names) if n == name]
        chains = []
        for i in idx:
            parent = os.path.dirname(min(e.path for e in rows[i][2]))
            chains.append([p for p in reversed(parent.split("/")) if p])
        pick = 0
        for depth in range(max(len(c) for c in chains)):
            seg = [c[depth] if depth < len(c) else "" for c in chains]
            if len(set(seg)) == len(seg):
                pick = depth
                break
        for i, chain in zip(idx, chains, strict=True):
            seg = chain[pick] if pick < len(chain) else ""
            out[i] = (f"{name}@{seg}", f"{rows[i][1]} ({seg})")
    taken = {key for key, _label in out}
    seen: set[str] = set()
    for i, (key, label) in enumerate(out):
        if key in seen:
            n = 2
            while f"{key}#{n}" in taken:
                n += 1
            taken.add(f"{key}#{n}")
            out[i] = (f"{key}#{n}", f"{label} #{n}")
        seen.add(key)
    return out


def _split_rows(option: Option, cleaner: CleanerDef, entries: list[Entry]) -> list[ScanResult]:
    """Rows of a ``split`` option, grouped per ``option.group_by``.

    ``entry``: one row per entry (key ``<id>:<basename>``); ``base``: one row per
    matched base directory (key ``<id>:<group name>``); ``label``: one row per
    selector label. Row keys are unique per option in every mode (the UI keys
    rows in a dict, so a duplicate would silently drop a row).
    """
    entries = sorted(_prune_nested(entries), key=lambda e: e.path)
    buckets: dict[tuple[str, str], list[Entry]] = {}
    for e in entries:
        if option.group_by == "base":
            ident = (os.path.dirname(e.path), e.group or os.path.basename(os.path.dirname(e.path)))
        elif option.group_by == "label":
            name = e.label or os.path.basename(e.path)
            ident = (name, name)
        else:
            ident = (e.path, os.path.basename(e.path))
        buckets.setdefault(ident, []).append(e)
    rows = [
        (name, (items[0].label or name) if option.group_by == "entry" else name, items)
        for (_ident, name), items in buckets.items()
    ]
    rows.sort(key=lambda r: min(e.path for e in r[2]))
    results = []
    for (name, label), (_n, _l, items) in zip(_disambiguate(rows), rows, strict=True):
        row_spec = procs.spec_for_child(os.path.basename(items[0].path)) if option.row_running else None
        results.append(
            ScanResult(
                key=f"{option.id}:{name}",
                option=option,
                cleaner=cleaner,
                label=label,
                running=row_spec,
                entries=items,
                size=sum(e.size for e in items),
                apparent=sum(e.apparent for e in items),
                count=sum(e.count for e in items),
                mtime=max(e.mtime for e in items),
                detail=items[0].path if len(items) == 1 else os.path.dirname(items[0].path),
            )
        )
    return results


HELPER_MISSING = N_("Install the .deb (or run `sudo make install-helper`) to enable system cleaning")


def root_size_for(option: Option, ctx: ScanContext) -> int | None:
    """Size measured by the helper ``--scan`` for this option's root action, if any.

    Looks at ``root_action`` first, then ``root_fallback`` (reusable for any
    option that is cleaned through the helper, e.g. report-only rows).
    """
    for action in (option.root_action, option.root_fallback):
        if action and action["id"] in ctx.root_sizes:
            return ctx.root_sizes[action["id"]]
    return None


def _fmt_bytes(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1000:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1000
    return f"{size:.1f} TB"


def _root_value_detail(option: Option, ctx: ScanContext) -> str | None:
    """Option detail from a non-size helper ``--scan`` value (snap.retain, timeshift.info)."""
    value = ctx.root_values.get(option.id)
    if option.id == "snap.retain" and isinstance(value, int) and not isinstance(value, bool):
        return _("Currently keeping {n} revisions").format(n=value)
    if option.id == "timeshift.info" and isinstance(value, dict):
        n, dev, free = value.get("snapshots"), value.get("device"), value.get("free_bytes")
        if not isinstance(n, int) or not isinstance(dev, str):
            return None
        text = _("{n} snapshots on {device}").format(n=n, device=dev)
        if isinstance(free, int):
            text += _(", {free} free").format(free=_fmt_bytes(free))
        return text
    return None


def _size_probe(result: ScanResult, option: Option, ctx: ScanContext) -> None:
    root_size = root_size_for(option, ctx)
    if root_size is not None and option.root_action:
        result.size = root_size
        return
    if option.probe and ctx.run_probes:
        p = commands.probe(option.probe, ctx.config)
        if p.size is None:
            if root_size is not None:
                # the user cannot query the tool (e.g. not in the docker group):
                # fall back to the size the helper measured as root. Options that
                # share a root id (docker.builder / builder_all) show the same
                # number; ``overlap`` totals count it once.
                result.size = root_size
            else:
                result.size_known = False
        else:
            result.size = p.size  # a size the user can see wins over root's
            result.approximate = p.approximate
        result.detail = p.detail
        return
    if root_size is not None:
        result.size = root_size
        return
    if option.probe_paths:
        seen: set[tuple[int, int]] = set()
        total = 0
        known = True
        for pattern in option.probe_paths:
            matches = safe_glob(pattern) if paths.has_glob(pattern) else [pattern]
            if paths.has_glob(pattern) and not matches:
                parent = paths.static_prefix(pattern)
                if os.path.isdir(parent) and not os.access(parent, os.R_OK | os.X_OK):
                    known = False
            for m in matches:
                if not os.path.lexists(m):
                    continue
                u = du(m, seen=seen, cancel=ctx.cancel)
                total += u.disk
                if u.errors:
                    known = False
        result.size = total
        result.size_known = known
        return
    result.size_known = False


# --------------------------------------------------------------------------
# the scanner
# --------------------------------------------------------------------------

ProgressFn = Callable[[str, int, int], None]
ResultFn = Callable[[CleanerDef, list[ScanResult], bool], None]


def scan(
    registry: Registry,
    ctx: ScanContext,
    *,
    progress: ProgressFn | None = None,
    on_cleaner: ResultFn | None = None,
    proc_root: str = "/proc",
    max_workers: int = MAX_WORKERS,
) -> dict[str, list[ScanResult]]:
    """Scan every cleaner in a thread pool. Returns {cleaner id: results}.

    *on_cleaner* is called from worker threads; UI code must marshal it to
    the main loop itself (``GLib.idle_add``).
    """
    ctx.known_dirs = registry.known_static_dirs()
    proc_list = list(procs.iter_procs(proc_root))  # all users; is_running filters per spec
    cleaners = list(registry.cleaners)
    total = len(cleaners)
    done = 0
    lock = threading.Lock()
    out: dict[str, list[ScanResult]] = {}

    def work(c: CleanerDef) -> None:
        nonlocal done
        results: list[ScanResult] = []
        if not ctx.cancel.is_set():
            for o in c.options:
                if ctx.cancel.is_set():
                    break
                try:
                    results.extend(scan_option(o, c, ctx))
                except Cancelled:
                    break
                except Exception as exc:  # one broken option never aborts the scan
                    r = ScanResult(
                        key=o.id, option=o, cleaner=c, label=o.label, unavailable=f"scan error: {exc}", size_known=False
                    )
                    results.append(r)
        running = procs.is_running(c.running, procs=proc_list)
        for r in results:
            if r.running is not None:
                r.running_now = procs.is_running(r.running, procs=proc_list)
        with lock:
            out[c.id] = results
            done += 1
            n = done
        if on_cleaner:
            on_cleaner(c, results, running)
        if progress:
            progress(c.label, n, total)

    with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="scan") as pool:
        list(pool.map(work, cleaners))
    return out


def running_map(registry: Registry, proc_root: str = "/proc") -> dict[str, bool]:
    proc_list = list(procs.iter_procs(proc_root))
    return {c.id: procs.is_running(c.running, procs=proc_list) for c in registry.cleaners}
