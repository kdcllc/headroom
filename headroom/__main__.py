"""Entry point: ``python3 -m headroom``."""

import os
import sys


def main() -> int:
    from .infrastructure.deleter import assert_rmtree_safe

    assert_rmtree_safe()
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
    except (ImportError, ValueError) as exc:
        print(
            "Headroom needs GTK 4 and libadwaita from apt:\n"
            "  sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1\n"
            f"({exc})",
            file=sys.stderr,
        )
        return 1
    from .interfaces.app import HeadroomApplication

    app = HeadroomApplication()
    code = app.run(sys.argv)
    if app.restart_requested:
        from .infrastructure import packaging

        if not packaging.in_snap() and os.path.exists("/usr/bin/headroom"):
            os.execv("/usr/bin/headroom", ["headroom"])
        os.execv(sys.executable, [sys.executable, "-m", "headroom"])
    return code


if __name__ == "__main__":
    sys.exit(main())
