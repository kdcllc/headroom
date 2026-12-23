"""In-app help content: topics, page mapping, search, shortcuts (toolkit-free)."""

import gettext
import re

import pytest

from headroom import i18n
from headroom.domain import help as h


class FakeFr(gettext.NullTranslations):
    def gettext(self, message):
        return "FR:" + message


def test_topics_have_unique_ids_and_content():
    assert len(h.TOPIC_IDS) == len(set(h.TOPIC_IDS))
    for t in h.TOPICS:
        assert re.fullmatch(r"[a-z][a-z-]*", t.id)
        assert t.title and t.icon.endswith("-symbolic")
        assert t.paragraphs and all(p.strip() for p in t.paragraphs)


@pytest.mark.parametrize("page,expected", [
    ("overview", "getting-started"), ("System", "system"), ("Code Editors", "ratings"),
    ("Developer Caches", "ratings"), ("downloads", "finders"), ("large", "finders"),
    ("junk", "finders"), ("result", "cleaning"), (None, "getting-started"), ("", "getting-started"),
])
def test_topic_for_page(page, expected):
    assert h.topic_for_page(page) == expected


def test_page_topics_point_at_existing_topics():
    for topic_id in h.PAGE_TOPICS.values():
        assert h.topic(topic_id).id == topic_id
    with pytest.raises(KeyError):
        h.topic("nope")


def test_search_is_case_insensitive_and_covers_body_text():
    assert [t.id for t in h.search("")] == list(h.TOPIC_IDS)
    assert "dry-run" in [t.id for t in h.search("DRY RUN")]
    assert "safety" in [t.id for t in h.search("gnupg")]      # body text, not the title
    assert h.search("zzz-no-such-text") == []


def test_text_is_translated_when_shown(monkeypatch):
    monkeypatch.setattr(i18n, "translation", FakeFr())
    t = h.topic("dry-run")
    assert t.translated_title() == "FR:Dry run"
    assert all(p.startswith("FR:") for p in t.translated_paragraphs())
    assert t.matches("FR:Dry")               # translated text is searchable
    assert t.matches("dry run")              # and so is the English


def test_shortcuts_cover_the_registered_accelerators():
    accels = {a for _g, items in h.SHORTCUTS for a, _d in items}
    assert {"F5", "<Primary>r", "<Primary>comma", "<Primary>q", "F1", "<Primary>question"} <= accels
