"""Checks for the static project site under site/ (stdlib only: no GTK, no display)."""

from __future__ import annotations

import os
import re
import struct
from html.parser import HTMLParser

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = os.path.join(ROOT, "site")
MAX_PNG = 614400
BAD_CHUNKS = {b"tEXt", b"zTXt", b"iTXt", b"eXIf"}
VOID = {"meta", "link", "img", "br", "hr", "input", "source", "area", "base", "col", "wbr"}
TEXT_EXT = {".html", ".css", ".svg", ".txt", ".md", ".json", ".xml", ".js"}


class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.errors: list[str] = []
        self.refs: list[tuple[str, str, str]] = []   # (tag, attr, value)
        self.imgs: list[dict] = []
        self.assets: list[tuple[str, str]] = []      # (kind, url) of loaded resources
        self.links: list[str | None] = []            # href of each open <a> (None when it has none)
        self.figures = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        for attr in ("href", "src"):
            if a.get(attr) is not None:
                self.refs.append((tag, attr, a[attr]))
        if tag == "a":
            self.links.append(a.get("href"))
        elif tag == "figure":
            self.figures += 1
        if tag == "img":
            a["_link"] = self.links[-1] if self.links else None
            self.imgs.append(a)
            self.assets.append(("img", a.get("src") or ""))
        elif tag == "script" and a.get("src") is not None:
            self.assets.append(("script", a["src"]))
        elif tag == "link" and "stylesheet" in (a.get("rel") or "").lower():
            self.assets.append(("stylesheet", a.get("href") or ""))
        if tag not in VOID:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID and self.stack:
            self.stack.pop()

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        if not self.stack or self.stack[-1] != tag:
            self.errors.append(f"unbalanced </{tag}> (open: {self.stack[-3:]})")
            if tag in self.stack:
                while self.stack and self.stack.pop() != tag:
                    pass
            if tag == "a" and self.links:
                self.links.pop()
            return
        self.stack.pop()
        if tag == "a" and self.links:
            self.links.pop()


def parse_html(path: str) -> Page:
    p = Page()
    with open(path, encoding="utf-8") as fh:
        p.feed(fh.read())
    p.close()
    return p


def is_remote(url: str) -> bool:
    return bool(re.match(r"(?i)(https?:)?//", url))


def png_chunks(path: str):
    with open(path, "rb") as fh:
        data = fh.read()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", f"{path}: not a PNG"
    pos = 8
    while pos < len(data):
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        yield data[pos + 4:pos + 8], data[pos + 8:pos + 8 + length]
        pos += 12 + length


# ---- the checks (each takes the site directory, so tests can run them on a scratch copy)
def check_html(site: str) -> list[str]:
    index = os.path.join(site, "index.html")
    if not os.path.isfile(index):
        return ["site/index.html is missing"]
    page = parse_html(index)
    problems = list(page.errors)
    if page.stack:
        problems.append(f"unclosed tags: {page.stack}")
    for tag, attr, url in page.refs:
        if is_remote(url) or url.startswith(("mailto:", "#")):
            continue
        target = os.path.normpath(os.path.join(site, url.split("#")[0].split("?")[0]))
        if not (target == site or target.startswith(site + os.sep)) or not os.path.exists(target):
            problems.append(f"<{tag} {attr}={url!r}> does not resolve to a file under site/")
    for img in page.imgs:
        if not (img.get("alt") or "").strip():
            problems.append(f"<img src={img.get('src')!r}> has no alt text")
    for kind, url in page.assets:
        if is_remote(url):
            problems.append(f"{kind} loads a remote asset: {url}")
    return problems


def check_gallery(site: str) -> list[str]:
    """Exactly 6 figures; each gallery image sits in a link to its own full-size PNG."""
    page = parse_html(os.path.join(site, "index.html"))
    problems: list[str] = []
    shots = [i for i in page.imgs if (i.get("src") or "").startswith("screenshots/")]
    if page.figures != 6 or len(shots) != 6:
        problems.append(f"gallery has {page.figures} figures and {len(shots)} screenshots (want 6)")
    for img in shots:
        if img["_link"] != img["src"]:
            problems.append(f"<img src={img['src']!r}> is not wrapped in a link to the full-size PNG")
    names = {os.path.basename(i["src"]) for i in shots}
    for want in ("downloads.png", "junk.png"):
        if want not in names:
            problems.append(f"{want} is missing from the gallery")
    return problems


def check_pngs(site: str) -> list[str]:
    problems: list[str] = []
    shots = os.path.join(site, "screenshots")
    names = sorted(f for f in os.listdir(shots) if f.lower().endswith(".png")) if os.path.isdir(shots) else []
    if not names:
        problems.append("site/screenshots has no PNG")
    index = os.path.join(site, "index.html")
    referenced = {os.path.normpath(os.path.join(site, u)) for _t, _a, u in parse_html(index).refs} \
        if os.path.isfile(index) else set()
    for name in names:
        path = os.path.join(shots, name)
        if path not in referenced:
            problems.append(f"{name} is not referenced by index.html")
        if os.path.getsize(path) > MAX_PNG:
            problems.append(f"{name} is larger than {MAX_PNG} bytes")
        try:
            chunks = list(png_chunks(path))
        except AssertionError as exc:
            problems.append(str(exc))
            continue
        width = struct.unpack(">I", chunks[0][1][:4])[0] if chunks and chunks[0][0] == b"IHDR" else 0
        if width < 800:
            problems.append(f"{name} is {width}px wide (< 800)")
        bad = sorted({k.decode() for k, _d in chunks} & {k.decode() for k in BAD_CHUNKS})
        if bad:
            problems.append(f"{name} has metadata chunks {bad}")
    return problems


def check_text(site: str) -> list[str]:
    problems: list[str] = []
    for dp, _dn, files in os.walk(site):
        for f in files:
            if os.path.splitext(f)[1].lower() not in TEXT_EXT:
                continue
            path = os.path.join(dp, f)
            text = open(path, encoding="utf-8", errors="replace").read()
            rel = os.path.relpath(path, site)
            if "/tmp/" in text or "pytest-of-" in text:
                problems.append(f"{rel} contains /tmp/ or pytest-of-")
            for m in re.finditer(r"/home/([^/\s\"'<>]*)", text):
                if m.group(1) != "alex":
                    problems.append(f"{rel} has a non-fictional home path: {m.group(0)}")
    return problems


CHECKS = {"html": check_html, "gallery": check_gallery, "png": check_pngs, "text": check_text}


@pytest.mark.parametrize("name", sorted(CHECKS))
def test_site(name):
    assert CHECKS[name](SITE) == []


def test_site_has_required_files():
    for rel in ("index.html", "style.css", "icon.svg", ".nojekyll"):
        assert os.path.isfile(os.path.join(SITE, rel)), rel


# ---- each check must bite on an injected violation (scratch copy of the site)
@pytest.fixture
def scratch(tmp_path):
    import shutil
    dst = tmp_path / "site"
    shutil.copytree(SITE, dst)
    return str(dst)


def _edit_index(site, old, new):
    path = os.path.join(site, "index.html")
    text = open(path, encoding="utf-8").read()
    assert old in text
    open(path, "w", encoding="utf-8").write(text.replace(old, new, 1))


def _add_png_chunk(path, kind, data=b"k\0v"):
    import zlib
    raw = open(path, "rb").read()
    chunk = struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    iend = raw.rindex(b"\x00\x00\x00\x00IEND")
    open(path, "wb").write(raw[:iend] + chunk + raw[iend:])


def test_clean_copy_passes(scratch):
    assert all(fn(scratch) == [] for fn in CHECKS.values())


def test_detects_tmp_path(scratch):
    _edit_index(scratch, "<footer>", "<footer><!-- /tmp/hr-demo/home -->")
    assert any("/tmp/" in p for p in check_text(scratch))


def test_detects_real_home_path(scratch):
    _edit_index(scratch, "<footer>", "<footer><!-- /home/someone/.cache -->")
    assert any("non-fictional home" in p for p in check_text(scratch))


def test_detects_missing_alt(scratch):
    _edit_index(scratch, 'alt="Headroom application icon"', 'alt=" "')
    assert any("no alt" in p for p in check_html(scratch))


def test_detects_cdn_script(scratch):
    _edit_index(scratch, "</head>", '<script src="https://cdn.example.com/x.js"></script></head>')
    assert any("remote asset" in p for p in check_html(scratch))


def test_detects_unbalanced_tags(scratch):
    _edit_index(scratch, "</main>", "")
    assert check_html(scratch)


def test_detects_unlinked_gallery_image(scratch):
    _edit_index(scratch, '<a href="screenshots/downloads.png">', "<a>")
    assert any("not wrapped in a link" in p for p in check_gallery(scratch))


def test_detects_missing_gallery_figure(scratch):
    _edit_index(scratch, '<figure>', "<div>")
    _edit_index(scratch, "</figure>", "</div>")
    assert any("want 6" in p for p in check_gallery(scratch))


def test_gallery_is_two_columns_and_wide():
    css = open(os.path.join(SITE, "style.css"), encoding="utf-8").read()
    assert "repeat(2,minmax(0,1fr))" in css and "main>section#screenshots{max-width:none}" in css


def test_demo_names_are_realistic():
    src = open(os.path.join(ROOT, "scripts", "screenshots.py"), encoding="utf-8").read()
    assert "CachedData/1.96.2-" in src and "go-build/3f/" in src
    assert not re.search(r"CachedData/(aaa|bbb)|go-build/aa/", src)


def test_detects_broken_local_link(scratch):
    _edit_index(scratch, 'href="style.css"', 'href="missing.css"')
    assert any("does not resolve" in p for p in check_html(scratch))


def test_detects_unreferenced_png(scratch):
    import shutil
    src = os.path.join(scratch, "screenshots")
    shutil.copy(os.path.join(src, sorted(os.listdir(src))[0]), os.path.join(src, "extra.png"))
    assert any("extra.png is not referenced" in p for p in check_pngs(scratch))


def test_detects_text_chunk(scratch):
    src = os.path.join(scratch, "screenshots")
    _add_png_chunk(os.path.join(src, sorted(os.listdir(src))[0]), b"tEXt")
    assert any("metadata chunks" in p for p in check_pngs(scratch))


def test_detects_oversize_png(scratch):
    src = os.path.join(scratch, "screenshots")
    path = os.path.join(src, sorted(os.listdir(src))[0])
    _add_png_chunk(path, b"prVt", b"\0" * (MAX_PNG + 1))
    assert any("larger than" in p for p in check_pngs(scratch))


# ---- the screenshot leak guard's path detection (scripts/screenshots.py imports no GTK at module level)
def _guard():
    import importlib.util
    spec = importlib.util.spec_from_file_location("screenshots_script", os.path.join(ROOT, "scripts", "screenshots.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.DemoGuard(["secret-host"], "/tmp/hr-demo-x/home"), mod.Leak


@pytest.mark.parametrize("text", [
    "System \u203a /var/real/path", "\u201c/etc/real\u201d", "a > /srv/real", "(/opt/real)", "'/opt/real'"])
def test_guard_flags_paths_after_symbols(text):
    guard, leak = _guard()
    with pytest.raises(leak):
        guard.check(text, "test")


@pytest.mark.parametrize("text", [
    "System (/)", "/home/alex/.cache \u203a x", "and/or", "github.com/kdcllc/headroom", "https://github.com/a/b",
    "\u201c/home/alex/x\u201d"])
def test_guard_allows_fictional_text(text):
    guard, _leak = _guard()
    guard.check(text, "test")


def test_guard_flags_forbidden_token():
    guard, leak = _guard()
    with pytest.raises(leak):
        guard.check("on secret-host now", "test")
