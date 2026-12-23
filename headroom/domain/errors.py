"""Errors that cross layers: raised by infrastructure, handled by application and interfaces."""

from __future__ import annotations

from ..i18n import MsgMixin


class HelperError(MsgMixin, Exception):
    """The privileged helper failed. ``str()`` is translated; ``.english`` is the untranslated text (logs)."""


class AuthCancelled(HelperError):
    """The user dismissed the polkit password prompt."""
