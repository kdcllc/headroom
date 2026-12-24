"""Pin the release asset names the updater depends on (no network)."""

import importlib.machinery
import importlib.util
import re
from pathlib import Path

import headroom
from headroom.domain import updates

ROOT = Path(__file__).resolve().parent.parent


def _helper():
    path = str(ROOT / "helper" / "headroom-helper")
    loader = importlib.machinery.SourceFileLoader("headroom_helper_contract", path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def test_release_workflow_produces_contract_assets():
    text = (ROOT / ".github" / "workflows" / "release.yml").read_text()
    assert "headroom_latest_all.deb" in text
    assert "SHA256SUMS" in text
    assert "grep -q ' headroom_latest_all.deb$' dist/SHA256SUMS || exit 1" in text


def test_asset_names_match_updater_and_helper():
    helper = _helper()
    assert updates.LATEST_DEB_NAME == "headroom_latest_all.deb"
    assert updates.SUMS_NAME == "SHA256SUMS"
    assert helper.UPDATE_DEB == updates.LATEST_DEB_NAME
    assert helper.UPDATE_SUMS == updates.SUMS_NAME
    assert updates.REPO in helper.UPDATE_BASE


def test_versioned_deb_name_regex():
    m = updates.DEB_NAME_RE.fullmatch("headroom_0.2.0+r12_all.deb")
    assert m and m.group(1) == "0.2.0+r12"


def test_changelog_and_metainfo_match_version():
    first = (ROOT / "debian" / "changelog").read_text().splitlines()[0]
    assert re.match(r"headroom \(([^)]+)\)", first).group(1) == headroom.__version__
    xml = (ROOT / "data" / "io.github.kdcllc.Headroom.metainfo.xml").read_text()
    assert re.search(r'<release version="([^"]+)"', xml).group(1) == headroom.__version__
