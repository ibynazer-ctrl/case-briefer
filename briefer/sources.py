"""Getting opinion text: CourtListener lookup, pasted text, or PDF upload."""

from __future__ import annotations

import html
import re
import time
from dataclasses import dataclass, field

import requests

API = "https://www.courtlistener.com/api/rest/v4"
TIMEOUT = 30  # CourtListener can be slow, especially for searches

# CourtListener opinion "type" values start with a number so they sort by priority.
# We map the common ones to readable labels; anything unknown falls back to "Opinion".
OPINION_LABELS = {
    "combined": "Combined opinion",
    "unanimous": "Unanimous opinion",
    "lead": "Majority / lead opinion",
    "plurality": "Plurality opinion",
    "concurrenceinpart": "Concurring in part / dissenting in part",
    "concurrence": "Concurrence",
    "dissent": "Dissent",
    "addendum": "Addendum",
    "remittitur": "Remittitur",
    "rehearing": "Rehearing",
    "onthemerits": "On the merits",
    "onmotiontostrike": "On motion to strike",
}


class SourceError(Exception):
    """Raised when opinion text can't be retrieved or read."""


@dataclass
class CaseSource:
    """Everything the briefer needs about one case."""

    case_name: str = "Untitled case"
    citation: str = ""
    court: str = ""
    date_filed: str = ""
    url: str = ""
    opinions: list[tuple[str, str]] = field(default_factory=list)  # (label, text)

    @property
    def full_text(self) -> str:
        parts = []
        for label, text in self.opinions:
            parts.append(f"===== {label.upper()} =====\n{text.strip()}")
        return "\n\n".join(parts)


# ---------------------------------------------------------------- helpers

def html_to_text(raw: str) -> str:
    """Turn CourtListener HTML into readable plain text."""
    raw = re.sub(r"(?is)<(script|style).*?</\1>", "", raw)
    raw = re.sub(r"(?i)<br\s*/?>", "\n", raw)
    raw = re.sub(r"(?i)</(p|div|h\d|li|blockquote|tr)>", "\n\n", raw)
    raw = re.sub(r"<[^>]+>", "", raw)
    text = html.unescape(raw)
    text = re.sub(r"[ \t ]+", " ", text)
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    return text.strip()


def opinion_label(type_value: str, author: str = "") -> str:
    key = re.sub(r"^\d+", "", (type_value or "").lower())
    label = OPINION_LABELS.get(key, "Opinion")
    return f"{label} ({author})" if author else label


def _headers(token: str | None) -> dict:
    h = {"User-Agent": "case-briefer (student portfolio project)"}
    if token:
        h["Authorization"] = f"Token {token}"
    return h


def _get(url: str, token: str | None, params: dict | None = None, retries: int = 4) -> dict:
    """GET with automatic waiting and retrying when CourtListener says "slow down" (429)."""
    for attempt in range(retries + 1):
        try:
            r = requests.get(url, headers=_headers(token), params=params, timeout=TIMEOUT)
        except (requests.Timeout, requests.ConnectionError) as e:
            if attempt >= 2:  # slow or flaky connection: try up to 3 times in total
                raise SourceError(
                    "CourtListener is responding slowly right now. Wait a moment and try again."
                ) from e
            time.sleep(2)
            continue
        except requests.RequestException as e:
            raise SourceError(f"Couldn't reach CourtListener: {e}") from e
        if r.status_code != 429 or attempt == retries:
            break
        wait = _retry_after(r, default=2 ** attempt * 2)  # 2, 4, 8, 16 seconds
        time.sleep(min(wait, 30))
    if r.status_code in (401, 403):
        raise SourceError(
            "CourtListener refused the request. Add a free CourtListener API token "
            "(COURTLISTENER_TOKEN) in the app's secrets."
        )
    if r.status_code == 429:
        raise SourceError(
            "CourtListener is still asking the app to slow down. Wait a minute and try again"
            + ("." if token else ", and add your COURTLISTENER_TOKEN (requests without one get much lower limits).")
        )
    if not r.ok:
        raise SourceError(f"CourtListener returned an error ({r.status_code}).")
    return r.json()


def _retry_after(r, default: float) -> float:
    try:
        return float(r.headers.get("Retry-After", default))
    except (TypeError, ValueError):
        return default


# Order used to pick the single "main" citation to display (official reporter first).
REPORTER_PRIORITY = [r" U\.S\. ", r" S\. ?Ct\. ", r" L\. ?Ed\. ", r" F\.(4th|3d|2d)? ", r" F\. ?Supp\.",
                     r" P\.(3d|2d)? ", r" N\.E\.", r" N\.W\.", r" S\.E\.", r" S\.W\.", r" A\.(3d|2d)? ", r" So\."]


def main_citation(cites: list[str]) -> str:
    """Pick the one citation a lawyer would cite (e.g. 384 U.S. 436), skipping LEXIS/WL numbers."""
    cites = [c for c in cites if c and "LEXIS" not in c and " WL " not in c]
    for pattern in REPORTER_PRIORITY:
        for c in cites:
            if re.search(pattern, f" {c} "):
                return c
    return cites[0] if cites else ""


# ---------------------------------------------------------------- CourtListener

def search_cases(query: str, token: str | None, limit: int = 8) -> list[dict]:
    """Search case law by name, citation or keywords. Returns simple result dicts."""
    query = query.strip()
    if not query:
        return []
    # A citation like "384 U.S. 436" works best as an exact-phrase citation search.
    if re.fullmatch(r"\d+\s+[A-Za-z0-9.\s]+?\s+\d+", query):
        q = f'citation:("{query}")'
    else:
        q = query
    data = _get(f"{API}/search/", token, params={"q": q, "type": "o", "order_by": "score desc"})
    results = []
    for item in data.get("results", [])[:limit]:
        cites = item.get("citation") or []
        results.append(
            {
                "cluster_id": item.get("cluster_id"),
                "case_name": item.get("caseName") or "Unknown case",
                "citation": main_citation(cites),
                "all_citations": ", ".join(cites),
                "cite_count": item.get("citeCount") or 0,
                "court": item.get("court") or "",
                "date_filed": (item.get("dateFiled") or "")[:10],
                "url": "https://www.courtlistener.com" + item["absolute_url"]
                if item.get("absolute_url")
                else "",
            }
        )
    # Among the best matches, show the most-cited (usually the landmark decision) first.
    results.sort(key=lambda r: r["cite_count"], reverse=True)
    return results


def fetch_case(result: dict, token: str | None) -> CaseSource:
    """Download every opinion (majority, concurrences, dissents) in a case."""
    cluster = _get(f"{API}/clusters/{result['cluster_id']}/", token,
                   params={"fields": "case_name,date_filed,sub_opinions"})
    source = CaseSource(
        case_name=result.get("case_name") or cluster.get("case_name") or "Unknown case",
        citation=result.get("citation", ""),
        court=result.get("court", ""),
        date_filed=result.get("date_filed") or cluster.get("date_filed", ""),
        url=result.get("url", ""),
    )
    fields = "type,author_str,html_with_citations,html_columbia,html_lawbox,xml_harvard,html,plain_text"
    for i, op_url in enumerate(cluster.get("sub_opinions", [])):
        if i:
            time.sleep(0.5)  # be polite: space out requests so we don't trip the rate limit
        op = _get(op_url, token, params={"fields": fields})
        text = ""
        for fld in ("html_with_citations", "html_columbia", "html_lawbox", "xml_harvard", "html"):
            if op.get(fld):
                text = html_to_text(op[fld])
                break
        if not text:
            text = (op.get("plain_text") or "").strip()
        if text:
            source.opinions.append((opinion_label(op.get("type", ""), op.get("author_str", "")), text))
    if not source.opinions:
        raise SourceError("CourtListener has no opinion text for this case. Try pasting it instead.")
    source.opinions = dedupe_combined(source.opinions)
    # Put the main opinion first, then concurrences, then dissents.
    source.opinions.sort(key=lambda o: _order(o[0]))
    return source


def dedupe_combined(opinions: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Some cases have BOTH a "combined opinion" (everything in one document) and the separate
    majority/concurrence/dissent opinions, so the same text appears twice. Keep the combined one
    when it covers about as much text as the separate ones together (it's often the only copy of
    some dissents); otherwise drop it."""
    combined = [o for o in opinions if o[0].startswith("Combined opinion")]
    separate = [o for o in opinions if not o[0].startswith("Combined opinion")]
    if not combined or not separate:
        return opinions
    combined_len = sum(len(t) for _, t in combined)
    separate_len = sum(len(t) for _, t in separate)
    return combined if combined_len >= 0.9 * separate_len else separate


def _order(label: str) -> int:
    lab = label.lower()
    if "dissent" in lab and "concurring" not in lab:
        return 3
    if "concur" in lab:
        return 2
    return 1


# ---------------------------------------------------------------- uploads

def from_pdf(file) -> str:
    from pypdf import PdfReader

    try:
        reader = PdfReader(file)
        pages = [p.extract_text() or "" for p in reader.pages]
    except Exception as e:  # pypdf raises many kinds of errors on bad files
        raise SourceError(f"Couldn't read that PDF: {e}") from e
    text = "\n\n".join(pages).strip()
    if len(text) < 200:
        raise SourceError(
            "That PDF has almost no selectable text (it may be a scan). "
            "Try a text-based PDF or paste the opinion instead."
        )
    return text
