"""A small pure-Python BERT WordPiece tokenizer that reads a Hugging Face `tokenizer.json`.

It covers what bge-small-en-v1.5 uses (BertNormalizer with lowercase and accent stripping,
BertPreTokenizer, WordPiece with "##", "[CLS] text [SEP]"), so hybrid retrieval needs only
onnxruntime and numpy, not the `tokenizers` package and its Hugging Face Hub dependencies.
On 12 Dec 2026 its ids matched `tokenizers` 0.23.3 exactly on every chunk text, heading and
smoke question of release index-2026-12-07 (docs/BUILD_LOG.md).
"""

from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass
from pathlib import Path


def _is_punct(ch: str) -> bool:
    cp = ord(ch)
    if 33 <= cp <= 47 or 58 <= cp <= 64 or 91 <= cp <= 96 or 123 <= cp <= 126:
        return True
    return unicodedata.category(ch).startswith("P")


def _is_cjk(cp: int) -> bool:
    return (
        0x4E00 <= cp <= 0x9FFF
        or 0x3400 <= cp <= 0x4DBF
        or 0x20000 <= cp <= 0x2A6DF
        or 0x2A700 <= cp <= 0x2B73F
        or 0x2B740 <= cp <= 0x2B81F
        or 0x2B820 <= cp <= 0x2CEAF
        or 0xF900 <= cp <= 0xFAFF
        or 0x2F800 <= cp <= 0x2FA1F
    )


def _normalise(text: str) -> str:
    out: list[str] = []
    for ch in text:
        cp = ord(ch)
        if cp == 0 or cp == 0xFFFD:
            continue
        cat = unicodedata.category(ch)
        if ch in "\t\n\r" or cat == "Zs":
            out.append(" ")
        elif cat.startswith("C"):  # control, format, private use, surrogate, unassigned
            continue
        elif _is_cjk(cp):
            out.append(f" {ch} ")
        else:
            out.append(ch)
    text = unicodedata.normalize("NFD", "".join(out).lower())
    return "".join(ch for ch in text if unicodedata.category(ch) != "Mn")


def _pre_tokenise(text: str) -> list[str]:
    words: list[str] = []
    for chunk in text.split():
        current = ""
        for ch in chunk:
            if _is_punct(ch):
                if current:
                    words.append(current)
                    current = ""
                words.append(ch)
            else:
                current += ch
        if current:
            words.append(current)
    return words


@dataclass
class Encoding:
    ids: list[int]
    attention_mask: list[int]
    type_ids: list[int]


class WordPieceTokenizer:
    def __init__(
        self,
        vocab: dict[str, int],
        unk: str = "[UNK]",
        prefix: str = "##",
        max_chars: int = 100,
        cls: str = "[CLS]",
        sep: str = "[SEP]",
        pad: str = "[PAD]",
    ):
        self.vocab = vocab
        self.unk_id = vocab[unk]
        self.prefix = prefix
        self.max_chars = max_chars
        self.cls_id, self.sep_id, self.pad_id = vocab[cls], vocab[sep], vocab.get(pad, 0)

    @classmethod
    def from_file(cls, path: Path) -> WordPieceTokenizer:
        data = json.loads(path.read_text(encoding="utf-8"))
        model = data["model"]
        if model.get("type") != "WordPiece":
            raise ValueError("tokenizer.json is not a WordPiece model")
        return cls(
            model["vocab"],
            unk=model.get("unk_token", "[UNK]"),
            prefix=model.get("continuing_subword_prefix", "##"),
            max_chars=model.get("max_input_chars_per_word", 100),
        )

    def _word_ids(self, word: str) -> list[int]:
        if len(word) > self.max_chars:
            return [self.unk_id]
        ids: list[int] = []
        start = 0
        while start < len(word):
            end = len(word)
            found = None
            while start < end:
                piece = word[start:end] if start == 0 else self.prefix + word[start:end]
                if piece in self.vocab:
                    found = self.vocab[piece]
                    break
                end -= 1
            if found is None:
                return [self.unk_id]
            ids.append(found)
            start = end
        return ids

    def encode(self, text: str, max_tokens: int = 512) -> list[int]:
        ids: list[int] = []
        for word in _pre_tokenise(_normalise(text)):
            ids.extend(self._word_ids(word))
        return [self.cls_id, *ids[: max_tokens - 2], self.sep_id]

    def encode_batch(self, texts: list[str], max_tokens: int = 512) -> list[Encoding]:
        """Encode and right-pad to the longest text in the batch."""
        seqs = [self.encode(t, max_tokens) for t in texts]
        width = max((len(s) for s in seqs), default=0)
        return [
            Encoding(
                ids=s + [self.pad_id] * (width - len(s)),
                attention_mask=[1] * len(s) + [0] * (width - len(s)),
                type_ids=[0] * width,
            )
            for s in seqs
        ]
