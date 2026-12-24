"""In-app help: topics, keyboard shortcuts and page -> topic mapping (toolkit-free).

Text is stored as English templates marked with ``N_`` and translated when shown,
so a catalogue installed after import still applies. A paragraph that starts with
``"• "`` is rendered as a bullet.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..i18n import N_, _

SITE_URL = "https://kdcllc.github.io/headroom/"
DEVELOPER = "King David Consulting LLC"
ISSUES_URL = "https://github.com/kdcllc/headroom/issues"


@dataclass(frozen=True)
class HelpTopic:
    id: str
    title: str
    icon: str
    paragraphs: tuple[str, ...]

    def translated_title(self) -> str:
        return _(self.title)

    def translated_paragraphs(self) -> list[str]:
        return [_(p) for p in self.paragraphs]

    def matches(self, query: str) -> bool:
        """Case-insensitive match of *query* against the title and text (English and translated)."""
        q = query.strip().casefold()
        if not q:
            return True
        texts = [self.title, *self.paragraphs, self.translated_title(), *self.translated_paragraphs()]
        return any(q in t.casefold() for t in texts)


TOPICS: tuple[HelpTopic, ...] = (
    HelpTopic(
        "getting-started",
        N_("Getting started"),
        "starred-symbolic",
        (
            N_(
                "Headroom finds caches, logs and leftovers that are safe to remove and shows how much space each one really uses on disk."
            ),
            N_("A typical session:"),
            N_("• Press Scan (F5). Results appear per app as each app finishes."),
            N_(
                "• Review the pre-selected Safe items in the sidebar categories, or press Select all Safe items on the Overview."
            ),
            N_("• Press Preview… to see every path and command that would run."),
            N_("• Switch off Dry run in the header bar, then press Clean…."),
            N_("Dry run is on by default, so you can try the whole flow without changing anything."),
        ),
    ),
    HelpTopic(
        "scanning",
        N_("Scanning"),
        "edit-find-symbolic",
        (
            N_("Scan (F5 or Ctrl+R) measures every cleaner in the background. You can keep browsing while it runs."),
            N_(
                "Sizes are the real space used on disk. Hard links are counted once, and the apparent size is shown in a tooltip."
            ),
            N_(
                "A size that starts with ~ is an estimate, for example unused Flatpak runtimes or the journal after vacuuming."
            ),
            N_(
                "Root-only locations are not measured by a normal scan. Use Scan system items (requires password) on the Overview to include them. Headroom never asks for a password at startup."
            ),
        ),
    ),
    HelpTopic(
        "ratings",
        N_("Selecting items and ratings"),
        "emblem-ok-symbolic",
        (
            N_("Every option has a rating:"),
            N_("• Safe: a cache the owning app rebuilds by itself."),
            N_("• Caution: visible side effects, such as re-downloads, lost UI state or extension data."),
            N_(
                "• Advanced: possible data loss or system impact. Hidden unless Preferences → Show advanced items is on."
            ),
            N_(
                "After a scan only Safe items whose app is not running are pre-selected. Caution and Advanced items are never pre-selected."
            ),
            N_(
                "Each app row has a checkbox for all its options. The ⓘ button on an option shows the exact paths or commands and the reason for its rating. A lock icon means the option needs the system helper."
            ),
            N_(
                "Report-only rows show a size but cannot be selected, because the data is not safe to remove automatically."
            ),
        ),
    ),
    HelpTopic(
        "preview",
        N_("Preview"),
        "view-list-symbolic",
        (
            N_(
                "Preview… lists every path that would be removed, with its size, type and date, plus the exact command line of any tool command."
            ),
            N_(
                "Type in the filter box to search by path or item. Untick a row to leave it out; Headroom remembers this for next time, and the row stays listed so you can tick it again."
            ),
            N_("Export list… saves the preview as a text file."),
        ),
    ),
    HelpTopic(
        "cleaning",
        N_("Cleaning and confirmation"),
        "edit-clear-all-symbolic",
        (
            N_("Clean… opens a confirmation that grows with the risk of what you selected:"),
            N_("• Caution items add a checkbox you must tick."),
            N_("• Advanced items also require typing DELETE."),
            N_("• Permanently deleting user files needs its own “I understand” checkbox."),
            N_(
                "If an affected app is running you can choose Retry or Skip these items. Headroom never closes or kills apps."
            ),
            N_(
                "The progress page has a Cancel button that stops after the current item. The result page shows what was freed, the change in free space, and ✓, ⚠ or ✗ for each item."
            ),
        ),
    ),
    HelpTopic(
        "dry-run",
        N_("Dry run"),
        "media-playback-pause-symbolic",
        (
            N_(
                "While Dry run is on (the DRY RUN label shows in the header bar), scanning, preview, confirmation and progress all run, but nothing is deleted. The result page reports what would have been freed."
            ),
            N_(
                "Preferences → Start in dry-run mode sets whether Dry run is on when Headroom starts. The header toggle changes only the current session."
            ),
        ),
    ),
    HelpTopic(
        "system",
        N_("System items and password"),
        "dialog-password-symbolic",
        (
            N_(
                "System items, such as the journal, APT caches, old snap revisions and /tmp, are cleaned by a small root helper."
            ),
            N_(
                "All selected system items run after one password prompt. The helper accepts only a fixed list of action names and limits, never file paths."
            ),
            N_(
                "If the helper is not installed, system items explain how to enable them: install the .deb package, or run sudo make install-helper from a source checkout."
            ),
        ),
    ),
    HelpTopic(
        "finders",
        N_("Downloads and large files"),
        "folder-download-symbolic",
        (
            N_("These pages search for your own files rather than caches:"),
            N_("• Downloads: files in your Downloads folder."),
            N_("• Large Files: files above the size threshold in your large-file folders (Preferences → Paths)."),
            N_(
                "• Project Junk: rebuildable folders inside your project roots, such as node_modules and build outputs, untouched for a while."
            ),
            N_(
                "Press Find (or Refresh) to search. Sort by any column, filter by type or age, and select the files you want to remove."
            ),
            N_(
                "By default these files are moved to the Trash. Permanent deletion is a separate action that asks for confirmation."
            ),
            N_("Folders such as Documents, Pictures and Desktop are never listed."),
        ),
    ),
    HelpTopic(
        "trash",
        N_("Trash and Undo"),
        "user-trash-symbolic",
        (
            N_(
                "Files moved to the Trash can be restored. After you press Done on the result page, an Undo toast puts them back."
            ),
            N_("Caches that were deleted cannot be restored, but the owning apps rebuild them as needed."),
            N_("Emptying the Trash itself is a Caution item under Trash & Desktop."),
        ),
    ),
    HelpTopic(
        "safety",
        N_("What is never touched"),
        "security-high-symbolic",
        (
            N_(
                "Deletion is only possible below known cache folders. A built-in deny-list always wins and protects, among others:"
            ),
            N_("• Your home folder itself, SSH and GnuPG keys, and keyrings."),
            N_("• Browser profiles, history, cookies and passwords."),
            N_("• Editor settings, keybindings, snippets, profiles and global state."),
            N_("• Documents, Pictures and Desktop."),
            N_(
                "• Mail profiles (Thunderbird), coding-agent sign-ins, memory and transcripts, credential files inside caches (tokens, keys), and installed program folders (~/.cargo/bin, ~/go/bin)."
            ),
            N_("• /etc, /usr, /boot, the package database, /var/lib/docker and every mount point."),
            N_(
                "Symbolic links are never followed, and every item is checked again just before it is removed. Add your own protected folders in Preferences → Paths → Excluded paths."
            ),
        ),
    ),
    HelpTopic(
        "preferences",
        N_("Preferences"),
        "preferences-system-symbolic",
        (
            N_("Open Preferences with Ctrl+, or from the main menu."),
            N_(
                "• General: show advanced items, start in dry-run mode, move user files to the Trash, and age and size thresholds."
            ),
            N_(
                "• System: journal size and age limits, snap revisions to keep, and /tmp and /var/tmp ages. These are applied by the system helper."
            ),
            N_("• Paths: excluded paths, project roots for the project-junk finder, and large-file folders."),
            N_("Settings are stored in ~/.config/headroom/config.json."),
        ),
    ),
    HelpTopic(
        "custom",
        N_("Custom cleaners"),
        "list-add-symbolic",
        (
            N_("You can add your own cleaners as JSON files in ~/.config/headroom/cleaners.d/."),
            N_(
                "Custom cleaners may only target paths inside your home folder, must be rated Caution or Advanced, and may only delete or move to the Trash. The deny-list still applies."
            ),
            N_("Invalid files are skipped and reported in the terminal. The README describes the full format."),
        ),
    ),
    HelpTopic(
        "logs",
        N_("Logs"),
        "document-open-recent-symbolic",
        (
            N_("Every clean writes a log with one line per path or command: the time, option, bytes and result."),
            N_("Open the latest log with View log on the result page or View Log in the main menu."),
            N_(
                "Logs are kept in $XDG_STATE_HOME/headroom/, usually ~/.local/state/headroom/. The last 30 runs are kept."
            ),
        ),
    ),
    HelpTopic(
        "troubleshooting",
        N_("Troubleshooting"),
        "dialog-question-symbolic",
        (
            N_(
                "• An app shows a running warning and its items are not pre-selected: close the app, then scan again or choose Retry when cleaning."
            ),
            N_("• System items cannot be selected: the system helper is not installed. Install the .deb package."),
            N_(
                "• An item is missing: it may be rated Advanced (turn on Show advanced items), inside an excluded path, or not present on this machine."
            ),
            N_(
                "• Space freed is smaller than expected: files still open by a program free their space only when the program closes them, and removing one of several hard links frees nothing."
            ),
            N_(
                "• Moving to the Trash fails on some removable drives. Headroom then offers to delete permanently instead."
            ),
        ),
    ),
)

TOPIC_IDS = tuple(t.id for t in TOPICS)

# Main-window page -> the topic F1 opens.
PAGE_TOPICS = {
    "overview": "getting-started",
    "System": "system",
    "Trash & Desktop": "trash",
    "downloads": "finders",
    "large": "finders",
    "junk": "finders",
    "progress": "cleaning",
    "result": "cleaning",
}


def topic(topic_id: str) -> HelpTopic:
    for t in TOPICS:
        if t.id == topic_id:
            return t
    raise KeyError(topic_id)


def topic_for_page(page: str | None) -> str:
    """Help topic for a main-window page; category pages open the ratings topic."""
    if not page:
        return TOPICS[0].id
    return PAGE_TOPICS.get(page, "ratings")


def search(query: str) -> list[HelpTopic]:
    return [t for t in TOPICS if t.matches(query)]


# Keyboard shortcuts: (group title, [(GTK accelerator, description), ...])
SHORTCUTS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    (
        N_("General"),
        (
            ("F5", N_("Scan")),
            ("<Primary>r", N_("Scan")),
            ("<Primary>comma", N_("Preferences")),
            ("<Primary>q", N_("Quit")),
        ),
    ),
    (
        N_("Help"),
        (
            ("F1", N_("Help")),
            ("<Primary>question", N_("Keyboard shortcuts")),
        ),
    ),
)
