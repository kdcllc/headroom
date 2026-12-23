"""gettext setup. All user-visible strings go through ``_``."""

import gettext
import os

DOMAIN = "headroom"
_here = os.path.dirname(os.path.abspath(__file__))
_localedirs = [os.path.join(os.path.dirname(_here), "build", "locale"), "/usr/share/locale"]
_localedir = next((d for d in _localedirs if os.path.isdir(d)), None)

translation = gettext.translation(DOMAIN, localedir=_localedir, fallback=True)


def _(message: str) -> str:
    """Translate *message* (looked up late, so a swapped ``translation`` applies)."""
    return translation.gettext(message)


def ngettext(singular: str, plural: str, n: int) -> str:
    return translation.ngettext(singular, plural, n)


def N_(message: str) -> str:  # noqa: N802 - gettext's conventional marker name
    """Mark *message* for extraction without translating it now.

    Reason strings that also reach the JSONL clean log stay English; they are
    marked with ``N_`` and translated only when displayed (``_(msg)``).
    """
    return message


class Msg:
    """A user-visible message kept as an English template plus parameters.

    ``english`` is what the JSONL log records; ``str()`` is the translated
    text for display (translated when asked, so a late-installed catalogue
    still applies).
    """

    __slots__ = ("template", "params")

    def __init__(self, template: str, **params: object) -> None:
        self.template = template
        self.params = params

    @property
    def english(self) -> str:
        return self.template.format(**self.params) if self.params else self.template

    def __str__(self) -> str:
        text = _(self.template)
        return text.format(**self.params) if self.params else text


class MsgMixin:
    """Exception mixin: ``str(exc)`` is translated, ``exc.english`` is not."""

    def __init__(self, template: str, **params: object) -> None:
        self.msg = Msg(template, **params)
        super().__init__(self.msg.english)  # type: ignore[call-arg]

    @property
    def english(self) -> str:
        return self.msg.english

    def __str__(self) -> str:
        return str(self.msg)
