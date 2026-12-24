"""Execute a :class:`CleanPlan`: delete / trash / truncate, run commands,
hand root actions to the privileged helper. Honors dry-run and cancellation.

Every entry is re-validated right before it is touched (re-``lstat``,
allow/deny re-check, same inode and filesystem as at scan time) to close the
time-of-check/time-of-use window. Removal works relative to a verified
parent directory file descriptor and never follows symlinks.
"""

from __future__ import annotations

import os
import shutil
import stat
import threading
import time
from collections.abc import Callable
from typing import Any

from ..domain import paths, planner
from ..domain.command_specs import render_args
from ..domain.models import CleanPlan, CleanReport, Entry, ItemResult, PlanItem
from ..i18n import N_, Msg, MsgMixin, _
from . import commands, privileged, selectors, trash
from .log import CleanLog

XBEL_EMPTY = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<xbel version="1.0"\n'
    '      xmlns:bookmark="http://www.freedesktop.org/standards/desktop-bookmarks"\n'
    '      xmlns:mime="http://www.freedesktop.org/standards/shared-mime-info"\n'
    ">\n</xbel>\n"
)

ProgressFn = Callable[[int, int, str], None]


class SafetyError(MsgMixin, Exception):
    pass


def assert_rmtree_safe() -> None:
    """Startup check required by the spec (we use our own fd-based remover,
    but refuse to run on a platform where even shutil.rmtree is unsafe)."""
    if not shutil.rmtree.avoids_symlink_attacks:
        raise SafetyError(N_("shutil.rmtree is not symlink-attack safe on this platform"))


# validate() reason that means "nothing to do"; compared untranslated
ALREADY_GONE = N_("already gone")


class _Stats:
    """Counters plus error messages: ``messages`` for display (translated),
    ``log_messages`` the same errors in English for the JSONL log."""

    __slots__ = ("freed", "deleted", "errors", "messages", "log_messages", "cancelled", "kept", "skipped")

    def __init__(self) -> None:
        self.freed = 0
        self.deleted = 0
        self.errors = 0
        self.cancelled = False
        self.kept: list[str] = []  # protected descendants left in place
        self.skipped = 0
        self.messages: list[str] = []
        self.log_messages: list[str] = []

    def error(self, template: str, **params: Any) -> None:
        """Record an error; *template* is an ``N_``-marked English format string.
        Parameters that are messages (``reason``, exceptions) carry ``english``."""
        self.errors += 1
        if len(self.messages) < 20:
            shown = {k: str(v) if hasattr(v, "english") else v for k, v in params.items()}
            raw = {k: getattr(v, "english", v) for k, v in params.items()}
            self.messages.append(_(template).format(**shown))
            self.log_messages.append(template.format(**raw))


_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)


def _freed_by(st: os.stat_result) -> int:
    # removing one of several hard links frees nothing
    if stat.S_ISDIR(st.st_mode) or st.st_nlink <= 1:
        return st.st_blocks * 512
    return 0


PROTECTED = N_("protected")


def _rm_at(
    pfd: int,
    name: str,
    dev: int,
    stats: _Stats,
    depth: int = 0,
    cancel: threading.Event | None = None,
    path: str = "",
    guard: Callable[[str], bool] | None = None,
) -> bool:
    """Remove *name* inside directory fd *pfd*. Never follows symlinks.

    A descendant for which *guard(path)* is true (deny-list) is kept, counted in
    ``stats.kept`` and makes this directory (and its parents) stay: that returns False
    without an error.

    *cancel* is checked before every entry, so a cancel stops a large tree
    within one entry; a directory that was not emptied is never removed."""
    if cancel is not None and cancel.is_set():
        stats.cancelled = True
        return False
    try:
        st = os.stat(name, dir_fd=pfd, follow_symlinks=False)
    except FileNotFoundError:
        return True
    except OSError as exc:
        stats.error(N_("{name}: {err}"), name=name, err=exc.strerror)
        return False
    if not stat.S_ISDIR(st.st_mode):
        try:
            os.unlink(name, dir_fd=pfd)
        except FileNotFoundError:
            return True
        except OSError as exc:
            stats.error(N_("{name}: {err}"), name=name, err=exc.strerror)
            return False
        stats.freed += _freed_by(st)
        stats.deleted += 1
        return True
    if st.st_dev != dev:
        stats.error(N_("{name}: on another filesystem, skipped"), name=name)
        return False
    if depth > 400:
        stats.error(N_("{name}: tree too deep"), name=name)
        return False
    try:
        fd = os.open(name, _DIR_FLAGS, dir_fd=pfd)
    except OSError as exc:
        stats.error(N_("{name}: {err}"), name=name, err=exc.strerror)
        return False
    ok = True
    try:
        fst = os.fstat(fd)
        if (fst.st_dev, fst.st_ino) != (st.st_dev, st.st_ino):
            stats.error(N_("{name}: changed while deleting"), name=name)
            return False
        with os.scandir(fd) as it:
            names = [e.name for e in it]
        for child in names:
            child_path = os.path.join(path, child) if path else ""
            if guard is not None and path and guard(child_path):
                stats.kept.append(child_path)
                ok = False
                continue
            ok = _rm_at(fd, child, dev, stats, depth + 1, cancel, child_path, guard) and ok
            if stats.cancelled:
                break
    except OSError as exc:
        stats.error(N_("{name}: {err}"), name=name, err=exc.strerror)
        ok = False
    finally:
        os.close(fd)
    if not ok:
        return False
    try:
        os.rmdir(name, dir_fd=pfd)
    except OSError as exc:
        stats.error(N_("{name}: {err}"), name=name, err=exc.strerror)
        return False
    stats.freed += st.st_blocks * 512
    return True


def _collect_protected(
    path: str, guard: Callable[[str], bool], stats: _Stats, cancel: threading.Event | None = None
) -> None:
    """Read-only twin of the removal walk: list the descendants of *path* that would be kept."""
    stack = [path]
    while stack:
        if cancel is not None and cancel.is_set():
            stats.cancelled = True
            return
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    if guard(e.path):
                        stats.kept.append(e.path)
                    elif e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
        except OSError:
            continue


class Deleter:
    def __init__(
        self,
        policy: paths.SafetyPolicy,
        *,
        dry_run: bool = True,
        log: CleanLog | None = None,
        cancel: threading.Event | None = None,
        progress: ProgressFn | None = None,
        trash_func: Callable[[str], str | None] | None = None,
        root_runner: Callable[..., list[dict[str, Any]]] | None = None,
        run_command: Callable[..., commands.CommandResult] | None = None,
        allow_permanent: bool = False,
    ):
        self.policy = policy
        self.allow_permanent = allow_permanent  # user content is trashed unless this is set
        self.dry_run = dry_run
        self.log = log
        self.cancel = cancel or threading.Event()
        self.progress = progress
        self.trash_func = trash_func or trash.trash
        self.root_runner = root_runner or privileged.run_plan
        self.run_command = run_command or commands.run
        self._done = 0
        self._total = 0
        self._last_progress = 0.0

    # -- progress / logging ---------------------------------------------------
    def _report(self, current: str, force: bool = False) -> None:
        if not self.progress:
            return
        now = time.monotonic()
        if force or now - self._last_progress >= 0.1:  # ~10 updates/s
            self._last_progress = now
            self.progress(self._done, self._total, current)

    def _log(self, option_id: str, result: str, **kw: Any) -> None:
        if self.log:
            self.log.write(option_id, result, **kw)

    # -- validation -------------------------------------------------------------
    def validate(self, e: Entry) -> tuple[os.stat_result | None, str]:
        """Re-check an entry right before acting on it (reason in English)."""
        st, why = self._check(e)
        return st, why.english if why else ""

    def _check(self, e: Entry) -> tuple[os.stat_result | None, Msg | None]:
        verdict = self.policy.check(e.path)
        if not verdict:
            return None, Msg(verdict.reason)
        if not paths.is_within(e.path, e.root):
            return None, Msg(N_("no longer inside its cleaning root"))
        try:
            st = os.lstat(e.path)
        except FileNotFoundError:
            return None, Msg(ALREADY_GONE)
        except OSError as exc:
            return None, Msg("{err}", err=exc.strerror or str(exc))
        kind = (
            "link"
            if stat.S_ISLNK(st.st_mode)
            else "dir"
            if stat.S_ISDIR(st.st_mode)
            else "file"
            if stat.S_ISREG(st.st_mode)
            else "other"
        )
        if kind != e.kind:
            return None, Msg(N_("changed since scan (was {was}, now {now})"), was=e.kind, now=kind)
        if e.ino and e.kind == "dir" and (st.st_dev, st.st_ino) != (e.dev, e.ino):
            return None, Msg(N_("replaced since scan"))
        if kind == "other":
            return None, Msg(N_("not a regular file or directory"))
        try:
            root_dev = os.lstat(os.path.realpath(e.root)).st_dev
        except OSError:
            root_dev = st.st_dev
        if st.st_dev != root_dev and not e.root.startswith("/media/"):
            return None, Msg(N_("on another filesystem than its cleaning root"))
        return st, None

    def _open_parent(self, e: Entry) -> int:
        parent = os.path.dirname(os.path.abspath(e.path))
        pfd = os.open(parent, _DIR_FLAGS)
        # authoritative location of what we actually opened
        real = os.readlink(f"/proc/self/fd/{pfd}")
        root_real = os.path.realpath(e.root)
        if paths.resolved_candidate(e.path) == root_real:
            ok = real == os.path.dirname(root_real)  # a file allow-root, e.g. ~/.xsession-errors
        else:
            ok = paths.is_within(real, root_real)
        if not ok:
            os.close(pfd)
            raise SafetyError(N_("parent of {path} resolved outside its root ({real})"), path=e.path, real=real)
        return pfd

    # -- actions --------------------------------------------------------------------
    def _delete_entry(self, e: Entry, item: PlanItem, stats: _Stats) -> None:
        oid = item.result.option.id
        if self.cancel.is_set():
            stats.cancelled = True
            return
        spec = commands.COMMANDS.get(item.result.option.command or "")
        if (spec is not None and spec.entry_re) or e.action == "command":
            # per-entry options are only ever acted on by their command, whatever e.action says
            self._run_entry_command(e, item, stats)
            return
        if e.report_only:
            stats.error(N_("{path}: {reason}"), path=e.path, reason=N_("report-only"))
            self._log(oid, "refused", path=e.path, error="report-only")
            return
        st, why = self._check(e)
        if st is None:
            assert why is not None
            if why.template == ALREADY_GONE:
                self._log(oid, "skipped", path=e.path, error=why.english)
                return
            stats.error(N_("{path}: {reason}"), path=e.path, reason=why)
            self._log(oid, "refused", path=e.path, error=why.english)
            return
        guard = self.policy.protected_below()
        action = e.action
        if action == "delete" and not self.allow_permanent and planner.is_user_content(item.result, e):
            action = "trash"
        if e.kind == "dir" and action in ("delete", "trash") and (self.dry_run or action == "trash"):
            # read-only walk through the same guard the removal uses
            found = _Stats()
            _collect_protected(e.path, guard, found, self.cancel)
            if found.cancelled:
                stats.cancelled = True
                return
            self._note_kept(oid, stats, found.kept)
            if found.kept and action == "trash":
                return  # a tree holding protected items is never moved as a whole
        if self.dry_run:
            stats.freed += e.size
            stats.deleted += e.count
            self._log(oid, "dry-run", path=e.path, bytes_=e.size, action=e.action)
            return
        before_err = stats.errors
        before_freed = stats.freed
        before_kept = len(stats.kept)
        try:
            if action == "trash":
                self._trash(e, item, stats)
            elif action == "truncate":
                self._truncate(e, st, stats, b"")
            elif action == "reset_xbel":
                self._truncate(e, st, stats, XBEL_EMPTY.encode())
            else:
                pfd = self._open_parent(e)
                try:
                    _rm_at(
                        pfd, os.path.basename(e.path), st.st_dev, stats, cancel=self.cancel, path=e.path, guard=guard
                    )
                finally:
                    os.close(pfd)
                self._note_kept(oid, stats, stats.kept[before_kept:], count=False)
                for comp in e.companions:
                    if stats.cancelled or self.cancel.is_set():
                        stats.cancelled = True
                        break
                    ce = Entry(path=comp, root=e.root, kind="file")
                    cst, _why = self._check(ce)
                    if cst is not None:
                        cfd = self._open_parent(ce)
                        try:
                            _rm_at(cfd, os.path.basename(comp), cst.st_dev, stats, cancel=self.cancel)
                        finally:
                            os.close(cfd)
        except trash.TrashError as exc:
            stats.error(N_("{path}: {reason}"), path=e.path, reason=exc)
            self.report.trash_failed.append(e)
        except (OSError, SafetyError) as exc:
            stats.error(N_("{path}: {reason}"), path=e.path, reason=exc)
        if stats.cancelled:
            self._log(oid, "cancelled", path=e.path, bytes_=stats.freed - before_freed, action=e.action)
            return
        ok = stats.errors == before_err
        # the log keeps English: never built from the translated stats.messages
        self._log(
            oid,
            "ok" if ok else "error",
            path=e.path,
            bytes_=stats.freed - before_freed,
            action=e.action,
            error=None if ok else "; ".join(stats.log_messages[-3:]),
        )

    def _note_kept(self, oid: str, stats: _Stats, kept: list[str], *, count: bool = True) -> None:
        """Record protected descendants that stay (counted as skipped, logged as "protected")."""
        stats.skipped += len(kept)
        if count:
            stats.kept.extend(kept)
        for p in kept:
            self._log(oid, "skipped", path=p, error=PROTECTED)

    @staticmethod
    def _ref_mismatch(command_id: str, spec: Any, e: Entry) -> str | None:
        """Reason the entry's argument is not what its path says it is (None when it is)."""
        if e.ref is None:
            return "entry argument missing"
        if spec.entry_kind == "path" and (
            os.path.abspath(e.ref) != os.path.abspath(e.path) or not paths.is_within(e.ref, e.root)
        ):
            return "entry argument is not the entry path"
        if command_id == "ollama.rm":
            parts = os.path.relpath(e.path, e.root).split(os.sep)
            if len(parts) != 5 or parts[0] != "manifests" or selectors.ollama_ref(*parts[1:]) != e.ref:
                return "model reference does not match its manifest path"
        elif command_id == "rustup.uninstall" and os.path.basename(e.path) != e.ref:
            return "toolchain does not match its directory"
        return None

    def _run_entry_command(self, e: Entry, item: PlanItem, stats: _Stats) -> None:
        """Run the row's per-entry command for *e*, re-validating everything first.

        Never falls back to deleting anything: the entry is only an argument of the command.
        """
        r = item.result
        oid = r.option.id
        spec = commands.COMMANDS.get(r.option.command or "")
        if spec is None or not spec.entry_re:
            stats.error(N_("{path}: {reason}"), path=e.path, reason=N_("not a per-entry command"))
            return
        if e.report_only:
            stats.error(N_("{path}: {reason}"), path=e.path, reason=N_("report-only"))
            self._log(oid, "refused", path=e.path, error="report-only")
            return
        st, why = self._check(e)
        if st is None:
            assert why is not None
            if why.template == ALREADY_GONE:
                self._log(oid, "skipped", path=e.path, error=why.english)
                return
            stats.error(N_("{path}: {reason}"), path=e.path, reason=why)
            self._log(oid, "refused", path=e.path, error=why.english)
            return
        bad = self._ref_mismatch(r.option.command or "", spec, e)
        if bad:
            stats.error(N_("{path}: {reason}"), path=e.path, reason=bad)
            self._log(oid, "refused", path=e.path, error=bad)
            return
        try:
            render_args(spec, e.ref)
        except ValueError as exc:
            stats.error(N_("{path}: {reason}"), path=e.path, reason=str(exc))
            self._log(oid, "refused", path=e.path, error=str(exc))
            return
        cwd: str | None = None
        if spec.cwd_from:
            cwd = e.cwd
            if not cwd or not os.path.isabs(cwd) or not os.path.isdir(cwd):
                stats.error(N_("{path}: {reason}"), path=e.path, reason=N_("workspace is missing"))
                self._log(oid, "refused", path=e.path, error="workspace missing")
                return
        argv = commands.resolve(r.option.command or "", e.ref)
        if argv is None:
            stats.error(N_("{path}: {reason}"), path=e.path, reason=_("needs {tool}").format(tool=spec.tools[0]))
            self._log(oid, "refused", path=e.path, error=f"needs {spec.tools[0]}")
            return
        if self.dry_run:
            stats.freed += e.size
            stats.deleted += 1
            self._log(oid, "dry-run", path=e.path, argv=argv, bytes_=e.size, cwd=cwd)
            return
        kw: dict[str, Any] = {"timeout": spec.timeout}
        if cwd:
            kw["cwd"] = cwd
        cr = self.run_command(argv, **kw)
        if cr.ok:
            stats.freed += e.size
            stats.deleted += 1
        else:
            stats.error(
                N_("{tool} exited {code}: {tail}"),
                tool=os.path.basename(argv[0]),
                code=cr.returncode,
                tail=(cr.stderr or cr.stdout).strip()[-300:],
            )
        self._log(
            oid,
            "ok" if cr.ok else "error",
            path=e.path,
            argv=argv,
            bytes_=e.size if cr.ok else 0,
            error=None if cr.ok else cr.stderr[-500:],
        )

    def _truncate(self, e: Entry, st: os.stat_result, stats: _Stats, content: bytes) -> None:
        if not stat.S_ISREG(st.st_mode):
            raise SafetyError(N_("truncate target is not a regular file"))
        pfd = self._open_parent(e)
        try:
            fd = os.open(
                os.path.basename(e.path),
                os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0),
                dir_fd=pfd,
            )
        finally:
            os.close(pfd)
        try:
            fst = os.fstat(fd)
            if (fst.st_dev, fst.st_ino) != (st.st_dev, st.st_ino) or not stat.S_ISREG(fst.st_mode):
                raise SafetyError(N_("file changed before truncation"))
            os.ftruncate(fd, 0)
            if content:
                os.write(fd, content)
            stats.freed += max(0, st.st_blocks * 512 - len(content))
            stats.deleted += 1
        finally:
            os.close(fd)

    def _trash(self, e: Entry, item: PlanItem, stats: _Stats) -> None:
        dest = self.trash_func(e.path)
        stats.freed += e.size
        stats.deleted += 1
        if dest:
            self.report.trashed.append((e.path, dest))

    # -- main -------------------------------------------------------------------------
    def run(self, plan: CleanPlan, *, on_item: Callable[[ItemResult], None] | None = None) -> CleanReport:
        self.dry_run = plan.dry_run or self.dry_run
        self.policy.invalidate()
        self.report = CleanReport(dry_run=self.dry_run)
        self.report.log_path = self.log.path if self.log else None
        self.report.statvfs_before = free_space(plan)
        self._total = max(plan.size, 1)
        self._done = 0
        self._log("_run", "start", dry_run=self.dry_run, items=len(plan.items), bytes_=plan.size)

        root_items: list[PlanItem] = []
        for item in plan.items:
            if self.cancel.is_set():
                self.report.cancelled = True
                break
            if item.root_actions:
                root_items.append(item)
                continue
            res = self._run_user_item(item)
            self.report.items.append(res)
            if on_item:
                on_item(res)

        if root_items and not self.cancel.is_set():
            for res in self._run_root_items(root_items):
                self.report.items.append(res)
                if on_item:
                    on_item(res)
        elif root_items:
            self.report.cancelled = True

        self.report.statvfs_after = free_space(plan)
        self._log("_run", "end", bytes_=self.report.freed, cancelled=self.report.cancelled)
        self._report("", force=True)
        return self.report

    def _run_user_item(self, item: PlanItem) -> ItemResult:
        r = item.result
        stats = _Stats()
        self._report(r.label, force=True)
        cancelled = False
        spec = commands.COMMANDS.get(r.option.command or "")
        per_entry = bool(spec and spec.entry_re)
        for argv in [] if per_entry else item.commands:
            if self.cancel.is_set():
                cancelled = True
                break
            self._report(" ".join(argv), force=True)
            if self.dry_run:
                self._log(r.option.id, "dry-run", argv=argv, bytes_=r.size)
                continue
            cr = self.run_command(
                argv,
                timeout=commands.COMMANDS[r.option.command].timeout if r.option.command in commands.COMMANDS else 600,
            )
            if not cr.ok and r.option.command != "gradle.stop":
                stats.error(
                    N_("{tool} exited {code}: {tail}"),
                    tool=os.path.basename(argv[0]),
                    code=cr.returncode,
                    tail=(cr.stderr or cr.stdout).strip()[-300:],
                )
            self._log(
                r.option.id,
                "ok" if cr.ok else "error",
                argv=argv,
                bytes_=r.size if cr.ok else 0,
                error=None if cr.ok else cr.stderr[-500:],
            )
        if item.commands and not item.entries:
            # the tool reports nothing structured; estimate from the scanned size
            stats.freed += r.size if stats.errors == 0 else 0
        for e in item.entries:
            if cancelled or self.cancel.is_set():
                cancelled = True
                break
            self._report(e.path)
            self._delete_entry(e, item, stats)
            self._done += e.size
            cancelled = stats.cancelled
        if not item.entries:
            self._done += item.size
        cancelled = cancelled or stats.cancelled
        if cancelled:
            self.report.cancelled = True
        status = (
            "cancelled"
            if cancelled
            else "dry-run"
            if self.dry_run
            else ("ok" if stats.errors == 0 else "partial" if stats.deleted else "failed")
        )
        return ItemResult(
            key=r.key,
            label=f"{r.cleaner.label} › {r.label}",
            status=status,
            freed=stats.freed,
            deleted=stats.deleted,
            errors=stats.errors,
            messages=stats.messages,
            skipped=stats.skipped,
        )

    def _run_root_items(self, items: list[PlanItem]) -> list[ItemResult]:
        actions = [a for it in items for a in it.root_actions]
        self._report(_("Waiting for authentication…"), force=True)
        if self.dry_run:
            for it in items:
                for a in it.root_actions:
                    self._log(
                        it.result.option.id,
                        "dry-run",
                        argv=["pkexec", privileged.helper_path(), "--plan-stdin"],
                        action=a,
                        bytes_=it.size,
                    )
            return [
                ItemResult(
                    key=it.result.key,
                    label=f"{it.result.cleaner.label} › {it.result.label}",
                    status="dry-run",
                    freed=it.size,
                )
                for it in items
            ]
        try:
            lines = self.root_runner(actions)
        except privileged.HelperError as exc:
            for it in items:
                self._log(it.result.option.id, "error", error=exc.english)
            return [
                ItemResult(key=it.result.key, label=it.result.label, status="failed", errors=1, messages=[str(exc)])
                for it in items
            ]
        by_id = {}
        for line in lines:
            by_id.setdefault(line.get("id"), []).append(line)
            self._log(
                f"root:{line.get('id')}",
                "ok" if line.get("ok") else "error",
                bytes_=int(line.get("freed_bytes") or 0),
                error=line.get("stderr_tail"),
                helper=line,
            )
        out = []
        for it in items:
            res = ItemResult(key=it.result.key, label=f"{it.result.cleaner.label} › {it.result.label}")
            for a in it.root_actions:
                got = by_id.get(a["id"], [])
                if not got:
                    res.errors += 1
                    res.messages.append(_("{id}: no result from helper").format(id=a["id"]))
                for line in got:
                    res.freed += int(line.get("freed_bytes") or 0)
                    if not line.get("ok"):
                        res.errors += 1
                        res.messages.append(
                            _("{id}: {detail}").format(
                                id=a["id"], detail=line.get("error") or line.get("stderr_tail") or _("failed")
                            )
                        )
            res.status = "ok" if res.errors == 0 else "failed"
            self._done += it.size
            out.append(res)
        return out


def free_space(plan: CleanPlan | None = None) -> dict[str, int]:
    """Free bytes per filesystem touched by the plan (keyed by a path on it)."""
    candidates = ["/", paths.home()]
    if plan:
        for it in plan.items:
            for e in it.entries[:1]:
                candidates.append(e.root)
    out: dict[str, int] = {}
    devs = set()
    for c in candidates:
        try:
            dev = os.stat(c).st_dev
            if dev in devs:
                continue
            devs.add(dev)
            st = os.statvfs(c)
            out[c] = st.f_bavail * st.f_frsize
        except OSError:
            pass
    return out
