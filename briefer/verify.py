"""Check that every quote in the brief really appears in the opinion.

Hallucinated quotes are the biggest risk in legal AI tools (lawyers have been sanctioned
for filing fake ones), so every quote is checked against the source text before it's shown.
"""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

_PUNCT_MAP = str.maketrans({
    "‘": "'", "’": "'", "“": '"', "”": '"',
    "–": "-", "—": "-", " ": " ", "­": "",
})


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_PUNCT_MAP)
    text = re.sub(r"-\s*\n\s*", "", text)        # words broken across lines in PDFs
    text = re.sub(r"\[\*?\d+\]|\*\d+", " ", text)  # star-paging markers like *437 or [*437]
    text = re.sub(r"\s+", " ", text)
    return text.strip().lower()


MIN_QUOTE_WORDS = 6  # shorter fragments ("Two hours later, the") can't really support a point


def check_quote(quote: str, source_norm: str) -> tuple[str, float]:
    """Return ('verified' | 'close' | 'too_short' | 'not_found', score)."""
    q = normalize(quote).strip(" \"'")
    if not q:
        return "not_found", 0.0
    if len(q.split()) < MIN_QUOTE_WORDS:
        return "too_short", 0.0
    if q in source_norm:
        return "verified", 1.0

    # Fuzzy fallback: find the best-matching window around the quote's opening words.
    words = q.split()
    anchor = " ".join(words[: min(4, len(words))])
    best = 0.0
    start = source_norm.find(anchor)
    tries = 0
    while start != -1 and tries < 50:
        window = source_norm[start : start + len(q) + 40]
        best = max(best, SequenceMatcher(None, q, window[: len(q)]).ratio())
        start = source_norm.find(anchor, start + 1)
        tries += 1
    if best >= 0.9:
        return "close", best
    return "not_found", best


def verify_brief(brief: dict, source_text: str, section_keys: list[str]) -> dict:
    """Return {section_key: [(quote, status, score), ...]} plus overall counts."""
    source_norm = normalize(source_text)
    results: dict = {}
    counts = {"verified": 0, "close": 0, "too_short": 0, "not_found": 0}
    for key in section_keys:
        section = brief.get(key) or {}
        checked = []
        for quote in section.get("quotes", []) or []:
            status, score = check_quote(quote, source_norm)
            counts[status] += 1
            checked.append((quote, status, score))
        results[key] = checked
    results["_counts"] = counts
    return results
