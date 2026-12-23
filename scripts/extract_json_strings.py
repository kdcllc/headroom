#!/usr/bin/env python3
"""Emit the translatable strings of data/cleaners/*.json for xgettext.

Every cleaner/option ``label`` and ``description`` becomes one ``_("...")``
line (C-style escaping, sorted, each string once), so ``xgettext
--language=Python`` ingests the output like source code. Usage::

    scripts/extract_json_strings.py [DATA_DIR] > build/json-strings.py
"""

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEYS = ("label", "description")


def _walk(node, out: set[str]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if key in KEYS and isinstance(value, str) and value.strip():
                out.add(value)
            else:
                _walk(value, out)
    elif isinstance(node, list):
        for value in node:
            _walk(value, out)


def collect(data_dir: str) -> list[str]:
    """Sorted, de-duplicated label/description strings under *data_dir*."""
    found: set[str] = set()
    for dirpath, dirnames, filenames in os.walk(data_dir):
        dirnames.sort()
        for name in sorted(filenames):
            if name.endswith(".json"):
                with open(os.path.join(dirpath, name), encoding="utf-8") as fh:
                    _walk(json.load(fh), found)
    return sorted(found)


def c_escape(text: str) -> str:
    return (text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
            .replace("\r", "\\r").replace("\t", "\\t"))


def render(strings: list[str]) -> str:
    return "".join(f'_("{c_escape(s)}")\n' for s in strings)


def main(argv: list[str]) -> int:
    data_dir = argv[1] if len(argv) > 1 else os.path.join(ROOT, "data", "cleaners")
    sys.stdout.write(render(collect(data_dir)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
