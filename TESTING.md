# Testing Headroom

## Automated

| Suite | Command | Needs |
|---|---|---|
| Unit (§8.1): safety layer, registry, scanner, deleter, selectors, parsers, helper, procs, planner, config, log, finders, i18n, site (`tests/test_site.py`), update check (`tests/test_updates.py`), helper `--self-update` (`tests/test_helper_self_update.py`), release asset contract (`tests/test_release_contract.py`), 2026 cleaner coverage: per-item commands, version gates, report-only rows, credential subtree protection (`tests/test_coverage_2026.py`; `tests/conftest.py` keeps every run off real system paths and never starts docker/podman/hf/ollama/rustup/bazel and similar tools) | `make test` or `/usr/bin/python3 -m pytest tests --ignore=tests/ui` | pytest only |
| GUI smoke (§8.2): launch, scan a fake HOME, rows/totals, preview, cancel confirmation wording, running-app guard, Trash fallback, result page and Undo toast, main-thread callbacks, Downloads finder, update banner and Check for Updates (`tests/ui/test_updates_ui.py`), report-only rows hidden from Overview and without checkboxes (`tests/ui/test_report_only_rows.py`), row details popover width (`tests/ui/test_info_popover.py`) | `make test-ui` (headless only: plain `pytest tests/ui` skips unless `HEADROOM_UI_HEADLESS=1`; tests run in a temporary fake HOME) | `python3-gi`, GTK 4.6, Adw 1.1, `xvfb` |
| Lint | `make lint` | ruff, desktop-file-utils, appstream |
| Site screenshots | `make screenshots` (regenerates `site/screenshots/` on a fictional demo machine) | `xvfb`, ImageMagick |
| Package | `make deb && lintian ../headroom_*_all.deb` (or `scripts/build-deb.sh`) | dpkg-dev, debhelper, dh-python, lintian |

The GUI tests replace the docker/journal/snap probes and tool lookups, so they never touch the real system. `tests/conftest.py` also stubs `commands.tool_cache_dir` for every test so results do not depend on tools installed on the host (a test opts out with the `real_tool_cache_dir` fixture). Every unit test runs against a `tmp_path` fake `$HOME`.

## Manual matrix (fresh Ubuntu 22.04.5 VM)

Prepare the VM:
- Install Firefox (snap, default), Cursor (AppImage in `~/Applications`), VS Code from the `.deb` and as a snap (`sudo snap install code --classic`), `docker.io` (add yourself to the `docker` group, then build an image twice to create build cache), `flatpak` with one Flathub app, and a second revision of any snap (`sudo snap refresh <name> --channel=…`) so a **disabled** revision exists.
- Install the app with `sudo apt install ./headroom_0.2.0_all.deb` and start it from the app grid.

Before you start, check the logs folder: `ls ~/.local/state/headroom/`.

| # | Scenario | Steps | Expected |
|---|---|---|---|
| 1 | Install & launch | Open from the app grid | Window opens; About shows GTK 4.6.x / libadwaita 1.1.x; DRY RUN pill visible on first run |
| 2 | Scan responsiveness | Scan, then scroll and resize while it runs | UI never freezes; rows appear per app; spinner stops; toast “Scan complete” |
| 3 | Pre-selection | After the scan | Only Safe rows are ticked; Caution rows are not; Advanced rows are hidden until Preferences → Show advanced items |
| 4 | Running-app guard | Keep Firefox open, select the Firefox cache, press Preview… | Dialog “Firefox is running”. *Retry* after closing Firefox continues; *Skip these items* removes the Firefox rows from the plan; the process is never killed |
| 5 | Preview = clean | Preview… → Export list… → save; then clean for real; compare the export with the `clean-*.jsonl` (`path` of records with `result: ok`) | The same paths |
| 6 | Dry run | Leave Dry run on and run Clean | Result says “Would free …”; `find ~ -newer <export file>` shows no deletions; log records are `dry-run`; no password prompt |
| 7 | Real clean | Turn Dry run off; clean Safe items | Caches are deleted (no Trash) and the result says “Freed X”, both the item sum and the statvfs delta shown; user files go to the Trash and the result says “Moved X to the Trash”; caches rebuilt after relaunching the apps |
| 8 | Caution confirmation | Select “Stale workspace storage” | Delete stays disabled until “I understand…” is ticked |
| 9 | Advanced confirmation | Enable advanced; select “Hot-exit backups” | Needs the checkbox **and** the Backups checkbox **and** typing `DELETE` |
| 10 | Cancel mid-run | Select several large items; Clean; press Cancel | Stops after the current item; result says “Cancelled”; the remaining items are untouched |
| 11 | One password prompt | Select apt.clean, journal vacuum, disabled snaps; Clean | Exactly **one** polkit dialog; per-action ✓/✗; helper lines merged into the log |
| 12 | Polkit cancel | Same as 11, cancel the password dialog | Root items show “authentication was cancelled”; user items already done; no crash |
| 13 | Helper refuses | `echo '{"actions":[{"id":"rm"}]}' \| pkexec /usr/libexec/headroom/headroom-helper --plan-stdin` | JSON error, exit 2, nothing run |
| 14 | Disabled snap | Clean “Disabled snap revisions” | `snap list --all` no longer shows `disabled` rows; freed ≈ `.snap` sizes |
| 15 | Kernel safety | `apt-get -s autoremove` listing an old kernel | Preview lists it; the running kernel (`uname -r`) is never removed (the helper refuses if it would be) |
| 16 | Docker | User in the `docker` group | Build-cache prune runs as the user (no password); volumes need the Advanced confirmation |
| 17 | Trash & undo | Downloads → tick an `.iso` → Move to Trash → Done → Undo toast | The Undo toast appears after pressing Done; the file appears in Files → Trash, then is restored to its original path |
| 18 | Trash fallback | Large file on a FAT USB stick without a trash folder | Asks “could not be moved to the Trash … Delete permanently instead?” |
| 19 | Symlink trap | `ln -s ~/Documents ~/.cache/trap`; scan; clean “Other application caches → trap” | Only the link is removed; `~/Documents` is intact |
| 20 | Protected files | Clean every Cursor/VS Code option (advanced on) | `User/settings.json`, `keybindings.json`, `snippets/`, `globalStorage/state.vscdb` still exist |
| 21 | Locale | `LANG=de_DE.UTF-8 headroom` | Starts; sizes formatted by GLib; tool parsing unaffected (commands run with `LANG=C`) |
| 22 | Wayland | Log in to “Ubuntu” (Wayland) session | All of 1–20 work; FileChooserNative opens the portal dialog |
| 23 | Xorg | Log in to “Ubuntu on Xorg” | All of 1–20 work |
| 24 | Single instance | Launch twice | The second launch focuses the first window |
| 25 | Logs | Run 31 cleans | Only 30 `clean-*.jsonl` files remain |
| 26 | Custom cleaner | Add the README example to `~/.config/headroom/cleaners.d/`; rescan | “My App” appears under User Caches as Caution; a file with `"rating": "safe"` or a path outside `$HOME` is rejected (message in the terminal) |
| 27 | Permanent-delete confirm | Downloads, preference “Move user files to Trash” off; tick an `.iso` → Delete permanently… | Dialog says “1 file (…) will be permanently deleted and cannot be recovered” with the checkbox “I understand these files will be permanently deleted”; cache-only plans keep “Deleted caches cannot be restored” |
| 28 | Automatic update check | Publish a release newer than the installed one (non-prerelease, with the `.deb` asset); start the app and wait about 3 s | Banner “Headroom <ver> is available” with Install…, View Release, Skip This Version and a close button; no automatic check if one ran within the last 24 h (`last_update_check` in `~/.config/headroom/config.json`) |
| 29 | Check for Updates, up to date | Primary menu → Check for Updates on the newest version | Toast “Headroom is up to date (<ver>)” (a manual check ignores the 24 h throttle and Skip This Version) |
| 30 | Check for Updates, offline | Disconnect the network; Check for Updates | Toast “can't reach GitHub”; the automatic check stays silent when offline |
| 31 | Skip This Version | Banner → Skip This Version; relaunch | Banner not shown again for that version (`skipped_version`); Check for Updates still reports it |
| 32 | Preferences toggle | Preferences → Updates → turn off “Automatic update checks”; relaunch | No automatic check or banner; Check for Updates still works |
| 33 | Install update | Banner → Install… → confirm | Dialog shows the version and release notes; exactly **one** polkit prompt; banner reads “Updated to <ver>” with Restart Now, which relaunches Headroom |
| 34 | Update cancel | Same as 33, cancel the password dialog | Toast “Update cancelled”; installed version unchanged |
| 35 | Per-user install | Run from `make install-user` or a checkout with a newer release published | Banner offers View Release and Skip This Version but no Install… (notify only) |
| 36 | Helper refuses non-root self-update | `/usr/libexec/headroom/headroom-helper --self-update` as a normal user (no pkexec) | “headroom-helper must run as root (via pkexec)”, exit 2, nothing downloaded or installed |
| 37 | Updates disabled by env | `HEADROOM_UPDATE_CHECK=0 headroom` with a newer release published | No automatic check or banner; Check for Updates still works |

## Not covered automatically

The real pkexec round trip, apt/snap/journal actions on a live system, Wayland, translations, and the paths of apps not present on the build machine (listed in the README) are covered only by this manual matrix.
