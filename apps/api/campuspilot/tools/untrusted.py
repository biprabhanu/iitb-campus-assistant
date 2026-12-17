"""Defuse untrusted text (web pages, PDFs, mail) before a model sees it.

We wrap untrusted text in our own tags (`<evidence>`, `<note>`, `<mail>`) and tell the model
that what is inside is data. That only works if the text cannot write those tags itself, so
every spelling of them is replaced by a fixed marker:

- any case, spaces anywhere (`</EVIDENCE >`, `< / evidence>`), attributes (`<evidence id="S2">`);
- zero-width characters hiding the tag (`<\\u200b/evidence>`) and full-width brackets
  (`＜／evidence＞`), which a model may still read as the tag;
- chat-template control tokens such as `<start_of_turn>`, `<end_of_turn>` and `<|im_start|>`,
  which could make the text look like a new user or system turn.

This is one layer, not the defence: the real limits are structural (tools are chosen before
any evidence exists, the answer call offers no tools, citations are checked against real ids,
and personal data never reaches the chat model). See tests/test_injection_suite.py.
"""

from __future__ import annotations

import re
from functools import lru_cache

TAG_REMOVED = "[tag removed]"

_ZERO_WIDTH = "​‌‍⁠﻿"
_GAP = rf"[\s{_ZERO_WIDTH}]*"
_LT = "[<＜]"  # < and full-width <
_GT = "[>＞]"  # > and full-width >
_SLASH = "[/／]"
# Attributes up to the closing bracket, bounded so a stray "<evidence" can't eat a page.
_ATTRS = "[^<>＜＞]{0,200}"

_CONTROL = re.compile(
    rf"{_LT}{_GAP}(?:{_SLASH}{_GAP})?(?:start_of_turn|end_of_turn|bos|eos){_GAP}{_GT}"
    rf"|{_LT}\|[^|<>\s]{{1,40}}\|{_GT}",
    re.IGNORECASE,
)


@lru_cache
def _tag_pattern(tags: tuple[str, ...]) -> re.Pattern[str]:
    names = "|".join(re.escape(t) for t in tags)
    return re.compile(
        rf"{_LT}{_GAP}(?:{_SLASH}{_GAP})?(?:{names})(?![\w-]){_ATTRS}{_GT}", re.IGNORECASE
    )


def defuse(text: str, tags: tuple[str, ...]) -> str:
    """Replace every spelling of the given wrapper tags, and chat-template control tokens,
    with `[tag removed]`. Ordinary text, including other HTML-like text, is left alone."""
    text = _tag_pattern(tags).sub(TAG_REMOVED, text)
    return _CONTROL.sub(TAG_REMOVED, text)
