# Case Briefer

**[▶ Try the live app](https://case-briefer-ibrahim.streamlit.app/)** · search a case like *Miranda v. Arizona* and get a quote-verified brief in under a minute.

An AI legal research tool that turns a court opinion into a structured case brief and **checks every supporting quote against the opinion text**, so readers can see which parts of the brief are grounded in the opinion and which aren't.

> Built by Ibrahim Nazer (Indiana University Bloomington) as part of a legal-AI portfolio, alongside the Privacy Policy Analyzer and the Contract Clause Finder.

## Why quote verification?

The biggest risk in legal AI is hallucination. Attorneys have been sanctioned for filing briefs with AI-invented quotes and cases. Case Briefer requires the model to back every section with exact quotes from the opinion, then checks each one with code:

| Mark | Meaning |
|---|---|
| ✅ Verified | The quote appears word for word in the opinion |
| 🟡 Close match | Nearly identical (≥90%), usually a formatting or OCR difference |
| ⚪ Too short | Under 6 words, too fragmentary to support the point |
| ❌ Not found | The quote isn't in the opinion. Treat that section with caution |

## Features

- **Three ways in:** search case law by name or citation (via the free [CourtListener](https://www.courtlistener.com) API), paste the opinion, or upload a PDF
- **Full cases, not just the majority:** pulls every opinion in a case (lead, concurrences, dissents) and briefs them together
- **Standard brief format:** Procedural History, Facts, Issue(s), Rule, Holding, Reasoning, Disposition, and Concurrences & Dissents, plus a one-line "bottom line"
- **Exports:** Word (.docx) and Markdown
- **Cost controls for a public demo:** a limited number of free briefs per session, or visitors can bring their own API key

## How it works

```
CourtListener / paste / PDF ──► opinion text
                                   │
                                   ▼
          Claude (structured tool output: each section + exact quotes)
                                   │
                                   ▼
        verify.py: normalize text, then exact and fuzzy match each quote
                                   │
                                   ▼
               Streamlit UI  ──►  .docx / .md export
```

| File | Purpose |
|---|---|
| `app.py` | Streamlit interface |
| `briefer/sources.py` | CourtListener search and download, PDF text extraction |
| `briefer/brief.py` | Prompt and JSON schema for the brief |
| `briefer/verify.py` | Quote verification |
| `briefer/export.py` | Word and Markdown export |
| `tests/` | Unit tests (`python -m pytest -q`) |

## Run it locally

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .streamlit/secrets.toml.example .streamlit/secrets.toml   # then fill in your keys
streamlit run app.py
```

## Deploy free on Streamlit Community Cloud

1. Push this repo to GitHub (the real `secrets.toml` is git-ignored, so keys never get uploaded).
2. Go to [share.streamlit.io](https://share.streamlit.io), click **Create app**, and pick this repo with `app.py` as the main file.
3. Under **Advanced settings → Secrets**, paste the contents of your `secrets.toml`.
4. Deploy.

## Limitations

- Briefs are AI-generated and can still misstate the law even when quotes verify. Always read the opinion.
- Scanned PDFs without selectable text aren't supported.
- Very long opinions (over ~400,000 characters) are truncated.
- This is not legal advice.

## Roadmap

- Pin cites (page numbers) for each verified quote
- Show where each cited case was later overruled or distinguished
- Feedback from law students and faculty on brief quality
