# Publishing Headroom to the Snap Store

The repository builds a **classic** snap (`snap/snapcraft.yaml`). CI builds it and runs a smoke test on every pull request. Every release attaches it to the GitHub release and, once the store credentials secret below exists, uploads it to the `edge` channel. A few steps can only be done by the publisher's Snap Store account. Do them once, in this order.

## 1. Register the name

1. Sign in at <https://snapcraft.io/account> with the publisher account (King David Consulting LLC).
2. Register `headroom` at <https://snapcraft.io/register-snap> (or `snapcraft register headroom`).
   - The name `headroom` is taken, so register another one (for example `headroom-cleaner`). Change `name:` in `snap/snapcraft.yaml` and the `name: headroom` assertion in `tests/test_snap.py` (`test_snapcraft_is_classic_on_core22`). The workflows, the build and the code read the name from `snapcraft.yaml` or accept any snap name. Use the new name in every `snapcraft` command and store URL below.

## 2. Request classic confinement

A classic snap can't be published until the store approves classic confinement for its name. Post in the **store-requests** category of <https://forum.snapcraft.io/> with a title like "Classic confinement request for headroom", and include:

- **What it is:** a disk-space cleaner for Ubuntu (GTK 4/libadwaita), published by King David Consulting LLC. Project site <https://kdcllc.github.io/headroom/>, source <https://github.com/kdcllc/headroom>.
- **Why strict confinement can't work:**
  - It reads, sizes and deletes caches in hidden folders across `$HOME`, such as `~/.cache`, `~/.config/Code` and `~/.cargo`. That needs many `personal-files` paths, and users can add their own cleaner definitions for further paths.
  - It runs host tools with fixed arguments: `docker`, `podman`, `apt-get`, `journalctl`, `snap`, `flatpak`, `ollama`, `rustup` and `bazel`.
  - For system cleaning (APT cache, journal, old snap revisions, `/var/tmp`) it runs its root helper through `pkexec`. The helper accepts only a fixed list of action IDs.
- **Safety model:**
  - Allow-list and deny-list, with the deny-list always winning.
  - Symlinks are never followed.
  - Commands come from a fixed allow-list and never go through a shell.
  - Every deletion is shown in a preview first.
  - See the "Safety model" section of the README.

Approval is a manual review and may take a few days or be declined.

## 3. Create the two store logins

Two logins keep a leaked CI credential away from `stable`. Each is limited to this snap and to one channel:

| Secret | Channel | Used by | Where it lives |
|---|---|---|---|
| `SNAPCRAFT_STORE_CREDENTIALS_EDGE` | `edge` | every merge: `release.yml` → `snap.yml` uploads and releases to edge | repository secret |
| `SNAPCRAFT_STORE_CREDENTIALS_STABLE` | `stable` | only the manual **Snap promote to stable** workflow (`snap-promote.yml`) | secret of the `snap-stable` environment |

1. Export the edge login (daily builds):

   ```sh
   snapcraft export-login --snaps=headroom --channels=edge \
     --acls=package_access,package_push,package_update,package_release --expires=2027-12-31 edge.txt
   ```

   In GitHub, open **Settings → Secrets and variables → Actions** and add a repository secret named `SNAPCRAFT_STORE_CREDENTIALS_EDGE` with the contents of `edge.txt`.

2. Export the stable login (promotion only; no upload rights):

   ```sh
   snapcraft export-login --snaps=headroom --channels=stable \
     --acls=package_access,package_release --expires=2027-12-31 stable.txt
   ```

   In **Settings → Environments**, create an environment named `snap-stable`. Add yourself under **Required reviewers**, so every promotion waits for your approval, and limit **Deployment branches** to `master`. Add an environment secret named `SNAPCRAFT_STORE_CREDENTIALS_STABLE` with the contents of `stable.txt`.

3. Delete `edge.txt` and `stable.txt`. Renew both logins before they expire.

Until the edge secret exists, releases still build the `.snap` and attach it to the GitHub release, and log a notice that they skipped the store upload.

## 4. Promote to stable

1. Test the edge build on a real machine: `sudo snap install headroom --classic --edge`.
2. Run **Actions → Snap promote to stable → Run workflow**. Leave *revision* empty to promote whatever is on edge, or enter a revision number from `snapcraft status headroom`.
3. Approve the `snap-stable` deployment when GitHub asks.

CI never publishes to `stable` on its own. You can also promote from the snap's **Releases** page at <https://snapcraft.io/headroom/releases>.

## Store listing

The summary, description and version come from `data/io.github.kdcllc.Headroom.metainfo.xml` and `headroom/__init__.py`. The website, source, issues and contact links come from `snap/snapcraft.yaml`. Add screenshots, a banner and a category (*Utilities* or *System*) on the snap's **Listing** page in the store dashboard; `img/` has screenshots you can upload.

## Building locally

```sh
sudo snap install snapcraft --classic
sudo snap install lxd && sudo lxd init --auto
snapcraft                                    # builds headroom_<version>_amd64.snap in an LXD container
sudo snap install --classic --dangerous ./headroom_*_amd64.snap
```

## How the snap differs from the .deb

- **The toolkit stack.** PyGObject, GTK 4.6 and libadwaita 1.1 come from the Ubuntu 22.04 archive, staged in the snap. Python 3.10 is the core22 base's (snapcraft never stages packages the base already ships). The launcher runs it through core22's own loader with `--library-path`, and `enable-patchelf` points the staged libraries at the snap and core22, so no `LD_LIBRARY_PATH` is set. Headroom gives the cleaning tools it runs (`docker`, `apt`, `pkexec`) a fixed, filtered environment. Host apps it opens, such as the browser, the file manager and Disk Usage Analyzer, get the host's values back: the launcher saves them as `HEADROOM_HOST_*`, and `headroom/interfaces/gtk/launch.py` restores them.
- **Detection doesn't trust the environment.** Headroom knows it is running from a snap from its own file location (`headroom/infrastructure/packaging.py`), never from `$SNAP`.
- **The root helper is the copy inside the snap.** It is root-owned and read-only on squashfs. It runs with the host's `/usr/bin/python3`. A snap can't install a polkit policy, so the password prompt is polkit's generic one.
- **Updates come from snapd.** The in-app GitHub update check is off.
