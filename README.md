<p align="center"><img src="img/icon.png" alt="Headroom icon" width="96"></p>

# Headroom

A native GTK4 / libadwaita disk-space cleaner for **Ubuntu 22.04 LTS (Jammy)**, built for developer machines where editor, browser and package caches quietly eat tens of gigabytes.

[![CI](https://github.com/kdcllc/headroom/actions/workflows/ci.yml/badge.svg)](https://github.com/kdcllc/headroom/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/kdcllc/headroom?include_prereleases)](https://github.com/kdcllc/headroom/releases/latest)
[![Ubuntu 22.04](https://img.shields.io/badge/ubuntu-22.04%20LTS-E95420?logo=ubuntu&logoColor=white)](#stack-verified-on-this-ubuntu-22045-machine)
[![GTK4 / libadwaita](https://img.shields.io/badge/GTK4-libadwaita-4A86CF)](https://gnome.pages.gitlab.gnome.org/libadwaita/)
[![License: GPL-3.0-or-later](https://img.shields.io/badge/license-GPL--3.0--or--later-blue)](LICENSE)

![Stand With Israel](img/IStandWithIsrael.png)

## Hire me

Please send [email](mailto:info@kingdavidconsulting.com) if you consider to **hire me**.

[![buymeacoffee](https://www.buymeacoffee.com/assets/img/custom_images/orange_img.png)](https://www.buymeacoffee.com/vyve0og)

## Give a Star! :star:

If you like or are using this project to learn or start your solution, please give it a star. Thanks!

## About

Headroom scans editor, Electron and browser caches, developer package caches, logs, old snap revisions, Docker leftovers, the Trash and large files. It shows the real on-disk size of each item, previews exactly what would be removed, and cleans only what you select. Root-only actions go through one polkit prompt and a small helper that accepts only a fixed list of action IDs.

Project site: <https://kdcllc.github.io/headroom/>

> **Dry run is on by default.** The whole flow (scan → select → preview → confirm → progress → result) runs without changing anything until you switch off **Dry run** in the header bar.

![Headroom overview](site/screenshots/overview.png)

## Features

- **🔍 Real on-disk sizes**: sizes come from allocated blocks with hard links counted once, so the numbers match what you actually get back.
- **🧹 82 cleaners, 199 options**: VS Code, Cursor and other Electron apps, browsers (including Chrome/Edge on-device AI models), JetBrains, pip/uv/Poetry/npm/Yarn/pnpm/Bun/Deno/Cargo/Go/Maven/Gradle/NuGet/conda caches, ccache/sccache/Bazel/Conan/vcpkg/pre-commit/mise, Hugging Face, Ollama and LM Studio models, rustup toolchains, coding-agent logs, Steam caches, logs and the journal, APT, old snap revisions, Docker and rootless Podman, Flatpak and the Trash. See [docs/CLEANERS.md](docs/CLEANERS.md).
- **🚦 Safe / Caution / Advanced ratings**: only Safe items whose app is not running are pre-selected; riskier items need extra confirmation.
- **👀 Preview before cleaning**: every path, size and date, plus the exact command line of any tool command. Search it, untick rows and export the list.
- **🛡️ Allow-list and deny-list safety**: deletion only below known cache roots; your keys, keyrings, browser and mail profiles, editor settings, coding-agent auth, memory and transcripts, installed tool binaries and documents are never touched.
- **🔗 No symlink following**: removal is fd-based with `O_NOFOLLOW`, and each entry is re-checked at delete time.
- **🏃 Running-app detection**: items belonging to a running app are held back; Headroom never kills processes.
- **🗑️ Trash with Undo**: Downloads, large files and project junk go to the Trash; permanent deletion is a separate, confirmed action.
- **🔐 One password prompt**: all root actions run through a single `pkexec` call to a stdlib-only helper that accepts fixed action IDs, never paths.
- **📦 Large files, project junk and Downloads finders**: find `node_modules`, build outputs and big files in the folders you choose.
- **🧩 Custom cleaners**: add your own JSON cleaners under `~/.config/headroom/cleaners.d/`.
- **❓ Built-in help**: press F1 for searchable help on the page you're on, and Ctrl+? for keyboard shortcuts.
- **📝 Logs of every run**: one JSONL record per path or command.
- **⬆️ Update checks**: a daily GitHub release check; `.deb` installs get a one-click, checksum-verified update, other installs a notification only. See [Updates](#updates).
- **🪶 No extra dependencies**: Python standard library plus GI from apt. No pip, no PPAs.

## Table of contents

- [Hire me](#hire-me)
- [Give a Star!](#give-a-star-star)
- [About](#about)
- [Screenshots](#screenshots)
- [Quick start](#quick-start)
- [Defaults chosen for this build](#defaults-chosen-for-this-build)
- [Install](#install)
- [Stack](#stack-verified-on-this-ubuntu-22045-machine)
- [Uninstall](#uninstall)
- [Using it](#using-it)
- [Updates](#updates)
- [Ratings](#ratings)
- [Safety model](#safety-model)
- [Adding a custom cleaner](#adding-a-custom-cleaner)
- [Architecture](#architecture)
- [Development](#development)
- [Releases](#releases)
- [Why a classic snap and no Flatpak](#why-a-classic-snap-and-no-flatpak)
- [Deviations from the spec](#deviations-from-the-spec-all-on-the-safe-side)
- [What was verified (and what wasn't)](#what-was-verified-and-what-wasnt)
- [Contributing](#contributing)
- [License](#license)

## Screenshots

Screenshots are generated from a fictional demo machine (`make screenshots`), so no real paths or sizes appear.

| Category view | Preview |
|---|---|
| ![Category view](site/screenshots/category.png) | ![Preview](site/screenshots/preview.png) |
| **Downloads** | **Project junk** |
| ![Downloads](site/screenshots/downloads.png) | ![Project junk](site/screenshots/junk.png) |

## Quick start

```sh
wget https://github.com/kdcllc/headroom/releases/latest/download/headroom_latest_all.deb
sudo apt install ./headroom_latest_all.deb
headroom
```

Press **F5** to scan, review the pre-selected Safe items, open **Preview…**, then switch off **Dry run** and press **Clean…** when you are sure.

## Defaults chosen for this build

| Decision | Value |
|---|---|
| Application ID (D-Bus, `.desktop`, icon, polkit prefix) | `io.github.kdcllc.Headroom` |
| Polkit action | `io.github.kdcllc.Headroom.run-helper` (`auth_admin_keep` for active sessions, `no` otherwise) |
| Maintainer | kdcllc &lt;info@kingdavidconsulting.com&gt; |
| License | GPL-3.0-or-later |
| Helper path | `/usr/libexec/headroom/headroom-helper` (root:root 0755) |
| Config / logs | `~/.config/headroom/config.json`, `$XDG_STATE_HOME/headroom/clean-*.jsonl` (last 30 kept) |
| Default limits | large files ≥ 500 MB · stale workspaces 90 days · journal 200 MB / 14 days · keep 2 snap revisions · `/tmp` 10 days · `/var/tmp` 30 days |
| Updates | daily GitHub release check (`auto_update_check` on); one-click install for `.deb` installs, notify-only otherwise |
| User files (Downloads, large files, project junk) | moved to Trash; permanent delete is a separate, confirmed action |

## Install

### Dependencies (apt only, no PPAs, no pip)

```sh
sudo apt update && sudo apt install -y python3 python3-gi python3-gi-cairo gir1.2-gtk-4.0 \
    gir1.2-adw-1 libadwaita-1-0 gir1.2-glib-2.0 policykit-1 desktop-file-utils
```

(`scripts/install-deps.sh` does the same; `scripts/install-deps.sh --dev` adds `python3-pytest xvfb gettext dpkg-dev debhelper dh-python lintian appstream imagemagick`. The dev extras also need ruff, which apt doesn't ship: `pipx install ruff` (or `uv tool install ruff`).)

Check the toolkit (`scripts/install-deps.sh` prints the same check):

```sh
python3 -c "import gi; gi.require_version('Gtk','4.0'); gi.require_version('Adw','1'); from gi.repository import Gtk, Adw; print(Gtk.get_major_version(), Gtk.get_minor_version(), Adw.get_major_version(), Adw.get_minor_version())"
# expected: 4 6 1 1
```

### From a GitHub Release (recommended: enables system cleaning)

Every pull request merged into `master` publishes a release with the `.deb` attached (see [Releases](#releases)):

```sh
wget https://github.com/kdcllc/headroom/releases/latest/download/headroom_latest_all.deb
sudo apt install ./headroom_latest_all.deb
```

A `.deb` install can then update itself in the app (see [Updates](#updates)).

### From the Snap Store

Once the snap is published (see [docs/SNAP.md](docs/SNAP.md)):

```sh
sudo snap install headroom --classic
```

The snap is a **classic** snap: it runs the same stack Headroom is tested on (the core22 base's Python 3.10, plus GTK 4.6 and libadwaita 1.1 staged from the Ubuntu 22.04 archive) and cleans your system exactly like the `.deb`. Differences:

- snapd updates it from the Snap Store, so the in-app GitHub update check, banner and **Check for Updates** are turned off;
- system cleaning runs the root helper shipped inside the snap (`/snap/headroom/<revision>/usr/libexec/headroom/headroom-helper`). A snap can't install a polkit policy, so the password prompt is polkit's generic "run as the super user" dialog rather than Headroom's own message;
- installing both the `.deb` and the snap works; each uses its own helper and cleaner definitions.

### From the .deb built locally

```sh
scripts/build-deb.sh dist              # dpkg-deb build, needs only dpkg (verified here)
# or, with debhelper + dh-python installed:
make deb                               # dpkg-buildpackage -us -uc -b  -> ../headroom_0.2.0_all.deb
sudo apt install ../headroom_*_all.deb # after make deb
# or, after scripts/build-deb.sh dist / make deb-simple:
sudo apt install ./dist/headroom_0.2.0_all.deb
```

Then start **Headroom** from the app grid, or run `headroom`.

### Per-user install (no root, no system cleaning)

```sh
make install-user        # ~/.local/lib/headroom, ~/.local/bin/headroom, .desktop + icon
make uninstall-user
```

### Run from the checkout

```sh
scripts/run-dev.sh       # = /usr/bin/python3 -m headroom
sudo make install-helper # optional: root-owned helper + polkit policy for testing system items
```

If the helper is not installed, system items show the message *“Install the .deb (or run `sudo make install-helper`) to enable system cleaning”*. The app never runs `pkexec` on a script you can write to.

## Stack (verified on this Ubuntu 22.04.5 machine)

| Component | Version found |
|---|---|
| Python (system) | 3.10.12 |
| python3-gi | 3.42.1 |
| GTK (gir1.2-gtk-4.0) | 4.6.9 |
| libadwaita (gir1.2-adw-1) | 1.1.7 |

The app uses only the standard library plus GI; running processes are found by reading `/proc`. At startup it shows an error dialog if GTK < 4.6 or libadwaita < 1.1. Every widget was checked against the installed 4.6/1.1 typelibs. Two facts from that check shaped the code:
- In libadwaita 1.1, row titles and subtitles are always parsed as Pango markup (there is no `use-markup` property yet), so all row text is escaped.
- `Adw.Toast` has no `button-clicked` signal in 1.1, so Undo uses an action (`win.undo-trash`).

## Uninstall

```sh
sudo apt remove headroom          # .deb install
make uninstall-user               # per-user install
sudo make uninstall-helper        # helper installed from a checkout
```

Your settings and logs stay in `~/.config/headroom/` and `$XDG_STATE_HOME/headroom/`; delete those folders to remove them too.

## Using it

1. **Scan** (F5). Scanning runs on worker threads, and rows appear per app as each app finishes.
2. Browse the sidebar categories. Each app row has a three-state checkbox; each option row shows its size, rating badge, a lock icon if it needs root, and an ⓘ popover with the exact paths or commands and the reason for the rating.
3. After a scan, only **Safe** items whose app is not running are pre-selected. **Caution** items are never pre-selected. **Advanced** items are hidden unless *Preferences → Show advanced items* is on.
4. **Preview…** lists every path, its size, type and date, plus the exact argv of any command. You can search it, untick rows (remembered for next time; unticked rows stay listed and can be re-ticked) and export it with *Export list…*.
5. **Clean…** opens a confirmation that scales with risk:
   - **Caution** items add a required checkbox.
   - **Advanced** items also require typing `DELETE`.
   - Some options (Backups, Docker volumes) add their own checkbox.
   - Permanently deleting user files says how many files will be permanently deleted and cannot be recovered, and needs its own “I understand” checkbox; caches say they cannot be restored. A mixed plan shows both.
   - Cancel is the default button.
6. If an affected app is running, you choose *Retry* or *Skip these items*. The app never kills processes.
7. The progress page has a Cancel button that stops after the current item. The result page shows both the sum of item sizes and the change in free space, plus ✓/⚠/✗ per item and **View log**. Trashed files get an **Undo** toast after you press **Done**; the result title reads “Moved … to the Trash”, and “Permanent deletions cannot be undone” appears only when something was permanently deleted.
8. **Scan system items (requires password)** on the Overview measures root-only locations. The app never asks for a password at startup.
9. **Help** (F1, or *Help* in the main menu) opens a searchable help window on the topic for the page you are on: getting started, scanning, ratings, preview, cleaning, dry run, system items, the finders, Trash and Undo, what is never touched, preferences, custom cleaners, logs and troubleshooting. **Keyboard Shortcuts** (Ctrl+?) lists every shortcut.

## Updates

Headroom checks GitHub for a newer release and, for `.deb` installs, can install it in one click. Snap installs skip all of this: snapd updates them from the Snap Store.

- **Check.** It reads `https://api.github.com/repos/kdcllc/headroom/releases/latest` without authentication (10 s timeout, 1 MiB cap). Drafts and prereleases are ignored. The version comes from the `headroom_<version>_all.deb` asset and is compared with Debian version ordering.
- **When.** About 3 s after the window opens, at most once per 24 h, in a background thread. Failures are silent (a logged warning) and retried the next day. **Check for Updates** in the main menu checks on demand, ignoring the throttle and any skipped version, and reports “up to date”, “can't reach GitHub”, a rate-limit message or an unexpected response in a toast.
- **Banner.** A newer version shows “Headroom *version* is available” with **Install…** (only for `.deb` installs: the root-owned helper is present and dpkg's `headroom` version equals the running version), **View Release**, **Skip This Version** and a close button. Other installs get notify-only.
- **Install.** **Install…** asks for confirmation (version, release notes, and a note that the password prompt authorises the system helper), then makes one polkit prompt and runs `pkexec /usr/libexec/headroom/headroom-helper --self-update`. It is disabled while a scan or clean runs. On success you can press **Restart Now**; cancelling reports “Update cancelled” and a failure reports the reason.
- **Helper.** `--self-update` takes no arguments and no input. It downloads `headroom_latest_all.deb` and `SHA256SUMS` itself from `github.com/kdcllc/headroom/releases/latest/download/` with certificate-verifying TLS. Redirects are allowed only to https `github.com`, `objects.githubusercontent.com` and `release-assets.githubusercontent.com`; downloads are capped at 64 MiB and 64 KiB, and go to a root-only temp directory under `/var/tmp` that is always removed. It requires a matching SHA-256, `Package: headroom`, `Architecture: all` and a version newer than the installed one, then runs `apt-get install -y --no-install-recommends --no-remove` on the file. It prints one JSON line (`self.update`).
- **Integrity limits.** Trust rests on HTTPS plus a `SHA256SUMS` file from the same release and the control-field checks above. There is no GPG signature, so a compromised release would pass.
- **Settings.** *Preferences → Updates → Automatic update checks* controls `auto_update_check` (default `true`). `last_update_check` (epoch seconds) and `skipped_version` are kept in `~/.config/headroom/config.json`. Setting the environment variable `HEADROOM_UPDATE_CHECK=0` disables the automatic check (the manual one still works).

## Ratings

- **Safe**: a regenerable cache; the owning app rebuilds it.
- **Caution**: visible side effects, such as re-downloads, lost UI state or extension data, or Docker images.
- **Advanced**: possible data loss or system impact, such as all workspace storage, unsaved-editor Backups, Docker volumes, APT lists, or truncating live logs.

The full list of every cleaner, path, method and rating is generated from the registry: **[docs/CLEANERS.md](docs/CLEANERS.md)** (`make docs` regenerates it).

## Safety model

- **Allow-list roots.** Deletion is possible only below known cache roots: `~/.cache`, `~/.var/app`, `~/snap`, known `~/.config/<App>` folders, the developer-cache roots, Downloads and the Trash. User-selected project roots are added for finder results only. `is_within()` resolves the root with `realpath` and uses `commonpath`; a candidate whose parent resolves outside its root is refused.
- **Deny-list wins** over everything: `$HOME`, `~/.ssh`, `~/.gnupg`, keyrings, Firefox profiles (deb, snap and Flatpak), Thunderbird profiles, `~/.cargo/bin`, `~/go/bin`, coding-agent auth/memory/transcripts (`~/.claude`, `~/.codex` auth and sessions, `~/.gemini`, `~/.copilot` except its logs), LM Studio conversations and presets, the Ollama key, credential-like files anywhere under `~/.cache` (`auth.json`, `*credentials*`, `*.pem`, tokens), editor `settings.json` / `keybindings.json` / `snippets` / `profiles` / `globalStorage` (only `state.vscdb.backup` is offered), `~/.vscode-shared`, `~/Documents`, `~/Pictures`, `~/Desktop`, `/etc`, `/usr`, `/boot`, `/var/lib/dpkg`, `/var/lib/docker`, `/var/cache/debconf`, and every mount point.
- **No symlink following.** Scanning uses `scandir(follow_symlinks=False)` and a custom glob that never follows symlinks for wildcard parts. Removal works relative to a parent directory fd opened with `O_NOFOLLOW`; its real location is checked through `/proc/self/fd`. Symlinks are unlinked, never followed. Removal never crosses filesystems (`st_dev`).
- **Re-validation at delete time.** Each entry is re-`lstat`ed and re-checked against the allow/deny lists. An entry is skipped if its type changed since the scan (for example, a directory swapped for a symlink) or if a directory's inode changed.
- **Per-item tool commands.** Ollama models, rustup toolchains and Bazel output bases are removed only through the tool itself (`ollama rm <model>`, `rustup toolchain uninstall <toolchain>`, `bazel --output_base=<base> clean --expunge`). The argument comes from the scanned entry, is checked against a strict pattern and re-derived at clean time, and is never passed through a shell. The default and pinned rustup toolchains are never offered. `bazel clean --expunge` runs in the owning workspace, so it reads that workspace's `.bazelrc` (and bazelisk's version pin); orphaned output bases are shown as size only.
- **Version gates and size-only rows.** Docker volume pruning is offered only on Engine 23+ (API 1.42) and `hf cache prune` only with `hf` 1.0+; when the version can't be read the option stays unavailable. Rows such as system-wide Ollama models and coding-agent transcripts show their size but can never be selected or cleaned.
- **Real sizes**: `st_blocks × 512`, with hard links counted once; the apparent size is shown in a tooltip. Removing one of several hard links counts as 0 bytes freed.
- **One error never aborts a run.** Each failure is counted, logged and shown per item.
- **No shell anywhere.** Every subprocess call uses argv lists, `shell=False`, a timeout and `LANG=C`.
- **Root helper** (stdlib only). It accepts `{"actions":[{"id":…, <bounded ints/bools>}]}` and nothing else: no paths and no strings beyond the IDs. It also has a `--self-update` mode (no arguments; see [Updates](#updates)); the cleaner action table is unchanged. It uses a fixed `PATH`, fd-based removal for `/tmp` and `/var/tmp` (files open by any process and files modified in the last 24 h are skipped), and emits one JSON line per action. All selected root actions run in **one** pkexec call.
- **Logs**: one JSONL record per path or command (timestamp, option, path/argv, bytes, result, error), with helper output merged in.
- **Single instance**: a fixed application ID. Clean is disabled while a scan runs, and vice versa.

## Adding a custom cleaner

Drop a JSON file into `~/.config/headroom/cleaners.d/`. Custom cleaners may target **only paths under `$HOME`** (still subject to the deny-list), must be rated `caution` or `advanced`, and may only `delete` or `trash`: no commands, no root actions, no templates.

```json
{
  "id": "myapp",
  "label": "My App",
  "category": "User Caches",
  "running": {"process_names": ["myapp"]},
  "options": [
    {
      "id": "myapp.cache",
      "label": "Render cache",
      "description": "Thumbnails My App rebuilds on start.",
      "rating": "caution",
      "requires_app_closed": true,
      "targets": [{"mode": "contents", "path": "~/myapp/render-cache", "min_age_days": 7}]
    }
  ]
}
```

The schema:
- **Target `mode`**: `contents` (children of a directory), `glob` (`**` only under a cache root), `dir`, `file`, or `truncate`. Mode `dir` needs a versioned/stale selector, `keep_newest_n`, `min_age_days` or `"versioned": true`.
- **Target `versioned`**: bool, default `false`. Marks a `dir` target whose entries are version directories, which satisfies the mode `dir` rule above.
- **Optional filters**: `exclude` (globs), `min_age_days`, `keep_newest_n`, and named `selector`s: `stale_workspace`, `superseded_extensions`, `versions`, `elf_core`, `owned_by_uid`, `snap_old_revisions`, `hf_models`, `maven_artifacts` (Maven artifact directories labelled with their groupId).
- **Option fields**: `split: true` gives one row per entry; `overlap` groups options that measure the same bytes, so totals count them once.
- **`row_running`**: bool, default `false`, valid only with `"split": true`. Each split row gets its own running-app check derived from the child name.
- **`group_by`**: `"entry"` (default), `"base"` or `"label"`; valid only with `"split": true`. It sets how the Preview groups split rows; row keys are unique per option.

Invalid files are skipped and reported in the terminal.

Two config keys in `~/.config/headroom/config.json` matter for user files: `large_file_roots` (default `["~"]`, the folders the Large Files finder scans) and `dry_run_default` (default `true`, the *Start in dry-run mode* preference; it seeds the header **Dry run** toggle at launch, and the two are independent after that). `journal_size_mb` (journal cap) accepts 50-100000 MB. Rotated-log cleaning removes only `.gz`, `.old` and `.<digit>` files and never hidden files. Preview groups split rows by the option's `group_by`, and at most 4 workers run at once.

## Architecture

A modular monolith in four layers, plus the root helper as a separate program ([ADR 0001](design/adr/0001-architecture.md)). Imports only point inward; `make design` and CI enforce it with import-linter contracts, so `domain` and `application` can never import GTK or `subprocess`.

```
headroom/
  __main__.py, i18n.py      entry point; gettext (shared by every layer)
  domain/          pure rules and data: no GTK, no subprocess, no writes (pyright strict)
    models.py        cleaner definitions, scan results, plans, reports
    paths.py         allow/deny lists, is_within, SafetyPolicy (read-only path resolution)
    ratings.py       pre-selection and visibility rules
    planner.py       selection -> CleanPlan, preview rows, export
    command_specs.py the allow-listed tool commands (data)
    parsers.py       snap / apt / journalctl / docker / flatpak output parsers
    errors.py        HelperError, AuthCancelled
    help.py          in-app help topics, F1 page mapping, keyboard shortcuts
    updates.py       version rules, release parsing, update errors, check throttle
  application/     use cases; imports domain only (pyright strict)
    ports.py         Backend, ConfigStore, RegistryView, UpdateSource: what the app needs from the system
    session.py       CleanSession: scan, select, plan, running-app guard, clean, rescan, undo
    updates.py       update-check use case (UpdateSource port is in ports.py)
  infrastructure/  adapters to the OS
    backend.py       SystemBackend: the Backend port on the real machine
    registry.py      JSON loading, templates, validation, Electron auto-discovery
    scanner.py       du-style sizing, symlink-safe glob, option -> rows (thread pool)
    selectors.py     stale workspaces, superseded extensions, versions, ELF core, …
    deleter.py       fd-based delete / trash / truncate, dry-run, cancel, report
    commands.py      runs allow-listed tool commands + size probes
    privileged.py    pkexec bridge (one prompt), helper ownership check, run_self_update
    updates.py       GitHubUpdateSource: GitHub release fetch, dpkg-query, helper install
    procs.py         running-app detection from /proc (comm, exe, cmdline, cgroup, SingletonLock)
    largefiles.py    large files, project junk, Downloads
    trash.py         freedesktop Trash (Gio when available) + restore
    config.py, log.py, disk.py
  interfaces/
    app.py           Adw.Application; composition root (SystemBackend -> MainWindow -> CleanSession; GitHubUpdateSource -> MainWindow)
    gtk/             window, category_view, overview, preview_dialog, confirm, progress_view,
                     help_window, largefiles_view, preferences, updates (banner + controller),
                     util, style.css
helper/headroom-helper     root helper (stdlib only; its action ids and limits are checked
                           against the registry by tests/test_helper_contract.py)
data/cleaners/*.json       the registry (+ _templates/)
```

The main window only binds widgets to `CleanSession`; the whole clean flow is unit-tested without a display in `tests/test_session.py`, using a fake `Backend`.

Threading: workers never touch GTK. Results go to the main loop with `GLib.idle_add(…)` returning `GLib.SOURCE_REMOVE`. Progress updates are throttled to about 10 per second, and cancellation uses a `threading.Event`.

## Development

```sh
make venv        # uv venv on /usr/bin/python3 with --system-site-packages (sees apt's gi) + pytest, ruff, pyright, import-linter, vulture
make test        # 748 unit tests (no GTK needed)
make test-ui     # 86 GUI tests, headless only (xvfb, HEADROOM_UI_HEADLESS=1; a fake HOME, nothing real is touched)
make lint        # ruff + desktop-file-validate + appstreamcli
make design      # design gate: pyright, import-linter layer contracts, layout, dead code
make docs        # regenerate docs/CLEANERS.md
make screenshots # regenerate site/screenshots from a fictional demo machine (needs xvfb, imagemagick)
make pot         # needs gettext: xgettext -> po/headroom.pot
```

CI (`.github/workflows/ci.yml`) runs on `ubuntu-22.04`. It installs the apt dependencies above, runs ruff, the unit tests and the GUI tests under xvfb, builds the `.deb` with `debian/rules clean` and `debian/rules binary` (which skips `dpkg-genbuildinfo`) and runs lintian.

## Releases

`.github/workflows/release.yml` runs when a pull request is **merged** into `master`; PRs closed without merging are ignored. You can also start it by hand (*Actions → Release → Run workflow*).

1. It reruns the full CI workflow on the merge commit. If any check fails, nothing is published.
2. It stamps the version `<__version__>+r<run number>` (e.g. `0.2.0+r7`) into `headroom/__init__.py` and `debian/changelog` with `scripts/set-version.sh`. Each merge gets a unique version that `apt` sees as an upgrade.
3. It builds the package with `debian/rules binary` and creates the GitHub Release `v0.2.0-r7` on that commit, with these assets:
   - `headroom_<version>_all.deb`
   - `headroom_latest_all.deb`, a stable name for the `releases/latest/download/` link
   - `SHA256SUMS`

   A **Verify release asset contract** step then fails the job if `dist/headroom_latest_all.deb`, `dist/SHA256SUMS` or the `SHA256SUMS` lines for `headroom_latest_all.deb` and `headroom_<version>_all.deb` are missing. The in-app updater and the helper depend on those exact names (`tests/test_release_contract.py` pins them).

   The release notes show the PR title plus GitHub's generated changelog.

4. The **snap** job (`.github/workflows/snap.yml`) builds the classic snap with the same version, installs it on the runner, smoke-tests it headless, attaches `headroom_<version>_amd64.snap` to the release and, when the edge-only `SNAPCRAFT_STORE_CREDENTIALS_EDGE` secret is set, publishes it to the Snap Store's `edge` channel. Promotion to `stable` is manual: **Actions → Snap promote to stable** (`.github/workflows/snap-promote.yml`) uses a separate stable-only `SNAPCRAFT_STORE_CREDENTIALS_STABLE` login in the protected `snap-stable` environment (see [docs/SNAP.md](docs/SNAP.md)). The same workflow builds and smoke-tests the snap on every pull request.

For a feature release, bump `__version__` in `headroom/__init__.py` in the PR (e.g. to `0.3.0`); the next merge publishes `0.3.0+rN`.

The workflow needs **Settings → Actions → General → Workflow permissions** to allow the job's `contents: write` token, which is the default for personal repositories.

## Why a classic snap and no Flatpak

Headroom has to read and delete other apps' data across `$HOME`, call host tools (`snap`, `apt-get`, `journalctl`, `docker`, `flatpak`) and escalate through pkexec. A sandboxed build would need `--filesystem=home`, host-command escapes and a polkit bridge, which defeats the sandbox. So there is no Flatpak and no strictly confined snap. The snap uses **classic** confinement, which runs unsandboxed like the `.deb`; publishing it needs the Snap Store's manual classic-confinement review (see [docs/SNAP.md](docs/SNAP.md)).

## Deviations from the spec (all on the safe side)

1. **Own fd-based remover instead of `shutil.rmtree`.** Python 3.10's `rmtree` has no `dir_fd`, so it can't operate relative to a verified parent fd. The app still asserts `shutil.rmtree.avoids_symlink_attacks` at startup, as required.
2. **Tool commands replace deletion** when the tool is installed (for example `pip cache purge`); otherwise the listed paths are deleted. The Go module cache, `gem cleanup`, Docker and Flatpak are **command-only**.
3. **Docker** runs as you if you can use the Docker socket (you're in the `docker` group); otherwise it runs through the helper.
4. **Added a "User Caches" sidebar category** for thumbnails, shader/font caches and `~/.cache/*`, which the spec's sidebar list didn't place.
5. **`/tmp/cursor-sandbox-cache`**: its *contents* that you own are removed, rather than the directory itself.
6. **Finders skip deny-listed folders.** Because the deny-list wins over everything, large files inside `~/Documents`, `~/Pictures` and `~/Desktop` are not listed.
7. **Hugging Face** rows delete the `models--*` directory directly; this is the spec's last-resort method, and it's equivalent to `hf cache rm` for one repo.
8. **Estimated sizes** are marked with `~`: unused Flatpak runtimes, the journal after vacuum, and `docker system prune`. `pnpm store prune` shows the whole store size, but only unreferenced packages are removed.
9. **Minimum window size** is 900×600 as specified, so the `Adw.Leaflet` folds only when the content can't fit (for example with large-text scaling).
10. **Rename mapping.** The spec's `jammy_cleaner` is `headroom`; extra core and UI modules exist (`parsers`, `planner`, `selectors`, `trash`, `overview`, `util`, `i18n`).
11. **Mode `command`** is an option-level allow-listed `command` field; unknown ids are rejected at load.
12. **`dry_run` is not passed to `commands`/`privileged`.** The Deleter gates before calling them, which is stricter than the spec.
13. **No keep-newest-session logic for editor logs.** The running-app guard blocks deleting a running editor's logs instead.
14. **Snap Code config root** is `~/snap/code/current/.config/Code` only; old revisions' config is still offered wholesale via `snap_revisions`.
15. **The helper never reads `PKEXEC_UID`**, because every target is a fixed system path.
16. **Widgets outside the spec §2 allow-list** are basic GTK 4.6 widgets or named elsewhere in the spec §5. This includes `Gtk.TreeExpander`, used by the grouped Preview.
17. **`infrastructure/trash.py` lazily imports `Gio`/`GLib`** (no Gtk/Adw) for `Gio.File.trash`, with a pure-Python fallback.
18. **Desktop entry** has all nine spec keys plus a harmless extra `GenericName`.
19. **Timeshift summary** shows snapshot count, backup device and (when printed) free space, but not snapshot size: `timeshift --list` prints no sizes.

## What was verified (and what wasn't)

**Verified by running, on this Ubuntu 22.04.5 machine:**
- 748 unit tests and 86 GUI tests (Xvfb, X11) pass. ruff is clean, `desktop-file-validate` reports only a hint about the spec's `Categories` line, and `appstreamcli validate` passes.
- A read-only scan of a real developer home took about 30 s and found, for example, 22 GB of uv cache, 20 GB of pip cache, 16 GB of Docker build cache, a 26 GB old VS Code Insiders snap revision, and a 22.7 GB Cursor `globalStorage` (report-only).
- A full UI flow in a throwaway `$HOME`:
  - Dry run changed nothing.
  - The real clean removed exactly the selected items; `settings.json` and `state.vscdb` were untouched, and `.xsession-errors` was truncated, not deleted.
  - The confirmation stayed disabled until the checkboxes were ticked and `DELETE` was typed.
  - All worker callbacks ran on the main thread.
- `scripts/build-deb.sh` builds the `.deb` (dpkg-deb only). Its contents and permissions were inspected; the packaged registry loaded 66 cleaners / 175 options when last built (the current source registry loads 82 / 199), and the packaged helper refuses to run without root.

**Not verified here** (see TESTING.md for the manual matrix):
- **Real `pkexec` runs of the helper.** The helper wasn't installed system-wide here; all its actions are unit-tested with a mocked `subprocess.run` and temporary directories.
- **A real self-update.** `--self-update` is tested only with mocked downloads and a mocked `apt-get`/`dpkg`; no real GitHub download or package install was run.
- **`dpkg-buildpackage` / `debian/rules binary` / lintian.** debhelper and dh-python aren't installed on this machine, so `make deb` can't run here; CI and the release workflow build with `debian/rules binary`, and CI runs lintian.
- **`sudo apt install ./headroom_*.deb`** on a clean VM.
- **A Wayland session.** Only X11 was tested, via Xvfb.
- **Translations.** No `.po` files yet, and `make pot` needs gettext, which isn't installed on this host, so no `.pot` was produced.
- **Paths for apps not installed here.** These are Slack, Discord, Teams, Obsidian, Postman, Element, Mattermost, Notion, Spotify, Edge, Chromium, the VS Code snap and Flatpak variants, VSCodium, JetBrains, Android, Unity, Homebrew, conda, Timeshift and Flatpak itself. They follow the documented layouts in the spec, but nothing here confirmed them on disk.

## Contributing

Issues and pull requests are welcome. Before opening a PR:

1. Run `make lint`, `make test` and `make test-ui` (see [Development](#development) and [TESTING.md](TESTING.md)).
2. Run `make docs` if you changed anything under `data/cleaners/`.
3. Keep every new cleaner on the safe side: allow-listed roots only, a rating that matches the real side effects, and a test for it.

Merged pull requests publish a release automatically (see [Releases](#releases)).

## License

Headroom is licensed under the [GNU General Public License v3.0 or later](LICENSE).
