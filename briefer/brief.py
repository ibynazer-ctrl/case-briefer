"""Generate a structured case brief with Claude, with supporting quotes for every section."""

from __future__ import annotations

import json
import re

import anthropic

DEFAULT_MODEL = "claude-sonnet-5-5"
MAX_SOURCE_CHARS = 400_000  # roughly 100k tokens; long enough for nearly every opinion

# (key, heading, instructions for the model)
SECTIONS = [
    ("procedural_history", "Procedural History",
     "How the case reached this court: lower court rulings, appeals, and what this court was asked to review."),
    ("facts", "Facts",
     "Only the legally relevant facts, in neutral language, in a few sentences."),
    ("issues", "Issue(s)",
     "The legal question(s) the court decided, each phrased as a yes/no question."),
    ("rule", "Rule",
     "The legal rule, test, statute or precedent the court applied."),
    ("holding", "Holding",
     "The court's answer to each issue, stated as a direct answer to the question."),
    ("reasoning", "Reasoning",
     "Why the court decided as it did: the key steps of its analysis and the policy reasons it gave."),
    ("disposition", "Disposition",
     "What the court did with the case (affirmed, reversed, remanded, vacated, etc.)."),
    ("separate_opinions", "Concurrences & Dissents",
     "Who wrote each concurrence or dissent and its main point. If there are none, say so."),
]

SYSTEM_PROMPT = """You are an experienced law clerk writing a case brief for an attorney.

Rules:
- Use ONLY the opinion text provided. Never add facts, citations or holdings from memory.
- Each section is its own plain-text field, with its quotes in the matching `_quotes` list. \
Never put markup, XML or other fields inside a text field.
- For every section, give 1-3 supporting quotes copied EXACTLY, word for word, from the opinion text \
(same spelling and punctuation; no ellipses inside a quote). Each quote must be a complete sentence \
or clause of 8-60 words that on its own supports the point; never a fragment. \
These quotes will be machine-checked against the opinion, so do not paraphrase inside them.
- If the opinion doesn't address something, say "Not stated in the opinion" and leave quotes empty.
- Write clearly and concisely, the way a careful junior associate would.
- Do not give legal advice."""


def _tool_schema() -> dict:
    """A FLAT schema (no nested objects): each section is a plain text field plus a
    `<section>_quotes` list. Models fill flat schemas far more reliably than nested ones."""
    props = {
        "case_name": {"type": "string", "description": "Short case name, e.g. 'Miranda v. Arizona'."},
        "citation": {"type": "string", "description": "Reporter citation if it appears in the text, else ''."},
        "court": {"type": "string", "description": "Deciding court, if stated."},
        "year": {"type": "string", "description": "Year decided, if stated."},
        "parties": {"type": "string", "description": "Who sued whom and each party's role (e.g. petitioner/respondent)."},
        "bottom_line": {"type": "string", "description": "One sentence an attorney could say in a hallway about why this case matters."},
    }
    for key, heading, desc in SECTIONS:
        props[key] = {"type": "string", "description": f"{heading}: {desc} Plain text only."}
        props[f"{key}_quotes"] = {
            "type": "array",
            "items": {"type": "string"},
            "maxItems": 3,
            "description": f"1-3 exact quotes from the opinion supporting the {heading} section.",
        }
    return {
        "name": "write_case_brief",
        "description": "Record the completed case brief. Every field is plain text or a list of plain-text quotes.",
        "input_schema": {"type": "object", "properties": props, "required": list(props.keys())},
    }


def generate_brief(opinion_text: str, api_key: str, model: str = DEFAULT_MODEL,
                   known: dict | None = None) -> tuple[dict, bool]:
    """Return (brief, was_truncated). `known` holds metadata we already have (name, citation...)."""
    truncated = len(opinion_text) > MAX_SOURCE_CHARS
    text = opinion_text[:MAX_SOURCE_CHARS]

    meta = ""
    if known:
        lines = [f"{k}: {v}" for k, v in known.items() if v]
        if lines:
            meta = "Known case details (from the court database):\n" + "\n".join(lines) + "\n\n"

    client = anthropic.Anthropic(api_key=api_key)
    messages = [{
        "role": "user",
        "content": f"{meta}<opinion>\n{text}\n</opinion>\n\n"
                   "Write the case brief by calling the write_case_brief tool.",
    }]
    # Newer Claude models don't allow *forcing* a tool call, so we let the model choose
    # ("auto"), tell it to use the tool, and ask once more if it answers in plain text instead.
    for _ in range(2):
        response = client.messages.create(
            model=model,
            max_tokens=8000,
            system=SYSTEM_PROMPT + "\n- Always respond by calling the write_case_brief tool.",
            tools=[_tool_schema()],
            tool_choice={"type": "auto"},
            messages=messages,
        )
        for block in response.content:
            if block.type == "tool_use" and block.name == "write_case_brief":
                return normalize_brief(block.input), truncated
        messages += [
            {"role": "assistant", "content": response.content},
            {"role": "user", "content": "Please record the brief by calling the write_case_brief tool now."},
        ]
    raise RuntimeError("The model didn't return a brief. Please try again.")


def _maybe_json(value):
    """Models sometimes send nested fields as JSON text instead of real objects; decode those."""
    if isinstance(value, str) and value.strip()[:1] in ("{", "["):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            pass
    return value


_PARAM_RE = re.compile(r'<parameter name="([^"]+)">(.*?)(?=</parameter>|<parameter name=|$)', re.S)


def _salvage_params(text: str) -> dict:
    """Recover fields if the model leaked tool markup like <parameter name="facts">...</parameter>
    into a text field."""
    found = {}
    for name, value in _PARAM_RE.findall(text):
        found.setdefault(name.strip(), _maybe_json(value.strip()))
    return found


def normalize_brief(raw) -> dict:
    """Make sure every section looks like {"summary": str, "quotes": [str, ...]}, whatever shape
    the model actually returned (flat fields, nested objects, JSON text or leaked markup)."""
    brief = _maybe_json(raw)
    if not isinstance(brief, dict):
        raise RuntimeError("The model returned the brief in an unexpected format. Please try again.")
    brief = dict(brief)

    # Salvage pass: pull out any fields hidden inside leaked <parameter> markup.
    for key, val in list(brief.items()):
        if isinstance(val, str) and "<parameter name=" in val:
            leaked = _salvage_params(val)
            if "summary" in leaked or "quotes" in leaked:  # it was this section's own nested fields
                brief[key] = {"summary": leaked.get("summary", ""), "quotes": leaked.get("quotes", [])}
            else:
                brief[key] = _PARAM_RE.split(val)[0].strip()
            for name, v in leaked.items():
                if name not in ("summary", "quotes") and not brief.get(name):
                    brief[name] = v

    out = {}
    for key in ("case_name", "citation", "court", "year", "parties", "bottom_line"):
        val = brief.get(key, "")
        out[key] = val.strip() if isinstance(val, str) else (json.dumps(val) if val else "")

    for key, _, _ in SECTIONS:
        sec = _maybe_json(brief.get(key))
        quotes = _maybe_json(brief.get(f"{key}_quotes", []))
        if isinstance(sec, dict):
            summary = sec.get("summary") or sec.get("text") or ""
            quotes = quotes or _maybe_json(sec.get("quotes", []))
        elif isinstance(sec, list):
            summary = "\n".join(str(x) for x in sec)
        else:
            summary = sec or ""
        if isinstance(quotes, str):
            quotes = [quotes] if quotes.strip() else []
        if not isinstance(quotes, list):
            quotes = []
        summary = summary if isinstance(summary, str) else str(summary)
        summary = re.sub(r"</?parameter[^>]*>", "", summary).strip()  # never show raw markup
        out[key] = {
            "summary": summary or "Not provided.",
            "quotes": [q for q in (re.sub(r"</?parameter[^>]*>", "", str(q)).strip() for q in quotes) if q][:3],
        }
    return out


def friendly_error(e: Exception) -> str:
    """Turn API errors into plain-English messages."""
    msg = str(e)
    if isinstance(e, anthropic.AuthenticationError):
        return "The Anthropic API key was rejected. Check that it was copied correctly."
    if "credit balance" in msg.lower():
        return "Your Anthropic account is out of credits. Add some under Billing on console.anthropic.com."
    if isinstance(e, anthropic.RateLimitError):
        return "Anthropic's rate limit was hit. Wait a minute and try again."
    if isinstance(e, anthropic.APIConnectionError):
        return "Couldn't reach Anthropic. Check your internet connection and try again."
    if isinstance(e, anthropic.NotFoundError) and "model" in msg.lower():
        return "That model name wasn't found. Check ANTHROPIC_MODEL in your secrets."
    return msg
