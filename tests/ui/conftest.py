"""UI tests only run headless (Xvfb): `make test-ui` and CI set HEADROOM_UI_HEADLESS=1.

Running `pytest tests/ui` from a desktop session would otherwise open real windows on the
user's screen. Every UI test also runs inside the fake HOME of tests/conftest.py, so nothing
outside a temporary directory is ever touched.
"""

import os

import pytest


def pytest_collection_modifyitems(config, items):
    if os.environ.get("HEADROOM_UI_HEADLESS") == "1":
        return
    skip = pytest.mark.skip(
        reason="UI tests run headless only: use `make test-ui` (sets HEADROOM_UI_HEADLESS=1 under xvfb-run)"
    )
    here = os.path.dirname(__file__)
    for item in items:
        if str(item.fspath).startswith(here):
            item.add_marker(skip)
