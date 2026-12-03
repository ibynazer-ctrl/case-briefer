"""Case Briefer — Streamlit app.

Run locally:  streamlit run app.py
"""

from __future__ import annotations

import re
from pathlib import Path

import streamlit as st

from briefer.brief import DEFAULT_MODEL, SECTIONS, friendly_error, generate_brief
from briefer.export import DISCLAIMER, to_docx, to_markdown
from briefer.sources import CaseSource, SourceError, fetch_case, from_pdf, search_cases
from briefer.verify import verify_brief

ICON = Path(__file__).parent / "assets" / "icon.png"  # § + check mark: legal text, verified quotes
st.set_page_config(page_title="Case Briefer", page_icon=str(ICON), layout="wide")


def secret(name: str, default=None):
    try:
        return st.secrets.get(name, default)
    except Exception:  # no secrets.toml at all
        return default


OWNER_KEY = secret("ANTHROPIC_API_KEY")
MODEL = secret("ANTHROPIC_MODEL", DEFAULT_MODEL)
CL_TOKEN = secret("COURTLISTENER_TOKEN")
FREE_LIMIT = int(secret("FREE_BRIEFS_PER_SESSION", 3))

ss = st.session_state
ss.setdefault("source", None)       # CaseSource ready to brief
ss.setdefault("results", [])        # search results
ss.setdefault("brief", None)
ss.setdefault("checks", None)
ss.setdefault("truncated", False)
ss.setdefault("used", 0)


@st.cache_data(ttl=3600, show_spinner=False)
def cached_search(query: str, token: str | None) -> list[dict]:
    return search_cases(query, token)


@st.cache_data(ttl=24 * 3600, show_spinner=False)
def cached_case(result: dict, token: str | None) -> CaseSource:
    return fetch_case(result, token)


def set_source(src: CaseSource):
    ss.source = src
    ss.brief = ss.checks = None


# ------------------------------------------------------------------ sidebar
with st.sidebar:
    st.header("⚖️ Case Briefer")
    st.caption(
        "Generates a structured case brief and checks every supporting quote "
        "against the opinion, so you can see what's grounded in the text."
    )
    user_key = st.text_input(
        "Your Anthropic API key (optional)",
        type="password",
        help="Used only for this session and never stored. Without one, you get "
        f"{FREE_LIMIT} free briefs per session on the demo key.",
    )
    counter = st.empty()  # filled in at the end of the script, after any brief is generated
    st.divider()
    st.caption(("✅ CourtListener token connected" if CL_TOKEN
                else "⚠️ No CourtListener token: case search may be slow or limited"))
    st.caption(DISCLAIMER)
    st.caption("Case law from [CourtListener](https://www.courtlistener.com) (Free Law Project).")

# ------------------------------------------------------------------ input
st.title("Case Briefer")
st.write("Pick a case three ways: search the case-law database, paste the opinion, or upload a PDF.")

tab_search, tab_paste, tab_pdf = st.tabs(["🔎 Search case law", "📋 Paste opinion", "📄 Upload PDF"])

with tab_search:
    with st.form("search"):
        q = st.text_input("Case name, citation or keywords",
                          placeholder='e.g. Miranda v. Arizona   or   384 U.S. 436')
        go = st.form_submit_button("Search")
    if go and q:
        try:
            with st.spinner("Searching CourtListener..."):
                ss.results = cached_search(q, CL_TOKEN)
            if not ss.results:
                st.info("No matches. Try the full case name or the reporter citation.")
        except SourceError as e:
            st.error(str(e))
    for i, r in enumerate(ss.results):
        c1, c2 = st.columns([5, 1])
        c1.markdown(
            f"**{r['case_name']}**  \n"
            f"{r['citation'] or 'No citation listed'} · {r['court']} · {r['date_filed']}"
        )
        if c2.button("Use this case", key=f"pick{i}"):
            try:
                with st.spinner("Downloading all opinions in the case (can take up to a minute for big cases)..."):
                    set_source(cached_case(r, CL_TOKEN))
            except SourceError as e:
                st.error(str(e))

with tab_paste:
    pasted = st.text_area("Opinion text", height=260,
                          placeholder="Paste the full opinion, including any concurrences and dissents.")
    name = st.text_input("Case name (optional)", key="paste_name")
    if st.button("Use this text", disabled=len(pasted.strip()) < 200):
        set_source(CaseSource(case_name=name or "Pasted opinion", opinions=[("Opinion text", pasted)]))
    if 0 < len(pasted.strip()) < 200:
        st.caption("Paste at least a few paragraphs.")

with tab_pdf:
    up = st.file_uploader("Opinion PDF (text-based, not a scan)", type=["pdf"])
    if up and st.button("Use this PDF"):
        try:
            text = from_pdf(up)
            set_source(CaseSource(case_name=re.sub(r"\.pdf$", "", up.name, flags=re.I),
                                  opinions=[("Opinion text (from PDF)", text)]))
        except SourceError as e:
            st.error(str(e))

# ------------------------------------------------------------------ brief
src: CaseSource | None = ss.source
if src:
    st.divider()
    st.subheader(f"Selected: {src.case_name}")
    meta = " · ".join(x for x in (src.citation, src.court, src.date_filed) if x)
    if meta:
        st.caption(meta)
    st.caption(
        f"{len(src.opinions)} opinion(s): " + ", ".join(lbl for lbl, _ in src.opinions)
        + f" · {len(src.full_text):,} characters"
    )
    with st.expander("Read the opinion text"):
        st.text(src.full_text[:200_000])

    key = user_key or OWNER_KEY
    over_limit = not user_key and ss.used >= FREE_LIMIT
    if not key:
        st.warning("Add an Anthropic API key in the sidebar to generate briefs.")
    elif over_limit:
        st.warning("You've used the free briefs for this session. Add your own API key in the sidebar to continue.")
    elif st.button("Generate brief", type="primary"):
        try:
            with st.spinner("Reading the opinion and writing the brief (usually 20–60 seconds)..."):
                brief, truncated = generate_brief(
                    src.full_text, key, MODEL,
                    known={"Case name": src.case_name if src.citation else "",
                           "Citation": src.citation, "Court": src.court, "Date filed": src.date_filed},
                )
            ss.brief, ss.truncated = brief, truncated
            ss.checks = verify_brief(brief, src.full_text, [k for k, _, _ in SECTIONS])
            if not user_key:
                ss.used += 1
        except Exception as e:
            st.error(f"Couldn't generate the brief: {friendly_error(e)}")

# ------------------------------------------------------------------ output
if ss.brief and ss.checks:
    b, checks = ss.brief, ss.checks
    st.divider()
    if ss.truncated:
        st.warning("This opinion was very long, so only the first part was briefed.")

    st.header(b.get("case_name") or "Case Brief")
    cap = " | ".join(x for x in (b.get("citation"), b.get("court"), b.get("year")) if x)
    if cap:
        st.caption(cap)
    if b.get("bottom_line"):
        st.info(f"**Bottom line:** {b['bottom_line']}")
    if b.get("parties"):
        st.markdown(f"**Parties:** {b['parties']}")

    c = checks["_counts"]
    total = sum(c.values())
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Quotes verified word-for-word", f"{c['verified']}/{total}")
    m2.metric("Close matches", c["close"])
    m3.metric("Too short to count", c["too_short"])
    m4.metric("Not found in opinion", c["not_found"])
    if c["not_found"]:
        st.error("Some quotes could not be found in the opinion. Treat those sections with extra caution.")

    icon = {"verified": "✅", "close": "🟡", "too_short": "⚪", "not_found": "❌"}
    for key_, heading, _ in SECTIONS:
        sec = b.get(key_) or {}
        st.subheader(heading)
        st.write(sec.get("summary", ""))
        for quote, status, score in checks.get(key_, []):
            note = {"verified": "verified", "close": f"close match ({score:.0%})",
                    "too_short": "too short to support the point", "not_found": "not found in opinion"}[status]
            st.markdown(f"> {icon[status]} *“{quote}”* — {note}")

    slug = re.sub(r"[^A-Za-z0-9]+", "_", b.get("case_name") or "case").strip("_")[:60]
    d1, d2 = st.columns(2)
    d1.download_button("Download Word (.docx)", to_docx(b, checks), f"{slug}_brief.docx",
                       mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    d2.download_button("Download Markdown", to_markdown(b, checks), f"{slug}_brief.md", mime="text/markdown")
    st.caption(DISCLAIMER)

if OWNER_KEY and not user_key:
    counter.caption(f"Free briefs left this session: {max(FREE_LIMIT - ss.used, 0)}")
