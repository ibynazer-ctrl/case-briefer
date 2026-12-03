"""Run with:  python -m pytest -q"""

from unittest.mock import MagicMock, patch

from briefer.brief import SECTIONS, _tool_schema
from briefer.export import to_docx, to_markdown
from briefer.sources import dedupe_combined, fetch_case, html_to_text, main_citation, opinion_label, search_cases
from briefer.verify import check_quote, normalize, verify_brief

OPINION = (
    "The prosecution may not use statements, whether exculpatory or inculpatory, stemming from "
    "custodial interrogation of the defendant unless it demonstrates the use of procedural "
    "safeguards effective to secure the privilege against self-incrimination. *444 By custodial "
    "interrogation, we mean questioning initiated by law enforcement officers after a person has "
    "been taken into custody. The judgments are reversed."
)


def test_exact_quote_verified():
    status, _ = check_quote("By custodial interrogation, we mean questioning initiated", normalize(OPINION))
    assert status == "verified"


def test_curly_quotes_and_star_paging_still_verify():
    q = "safeguards effective to secure the privilege against self‑incrimination. By custodial interrogation"
    status, _ = check_quote(q.replace("‑", "-"), normalize(OPINION))
    assert status == "verified"


def test_small_typo_is_close_match():
    status, _ = check_quote(
        "questioning initiated by law enforcment officers after a person has been taken into custody",
        normalize(OPINION),
    )
    assert status == "close"


def test_invented_quote_not_found():
    status, _ = check_quote("Miranda warnings are optional in traffic stops.", normalize(OPINION))
    assert status == "not_found"


def fake_brief():
    b = {"case_name": "Miranda v. Arizona", "citation": "384 U.S. 436", "court": "U.S. Supreme Court",
         "year": "1966", "parties": "Miranda (petitioner) v. Arizona (respondent)",
         "bottom_line": "Custodial statements need procedural safeguards."}
    for key, _, _ in SECTIONS:
        b[key] = {"summary": f"Summary of {key}.", "quotes": []}
    b["disposition"]["quotes"] = ["questioning initiated by law enforcement officers after a person has been taken into custody.", "This entire quote is completely made up by the model."]
    return b


def test_verify_and_exports():
    b = fake_brief()
    checks = verify_brief(b, OPINION, [k for k, _, _ in SECTIONS])
    assert checks["_counts"] == {"verified": 1, "close": 0, "too_short": 0, "not_found": 1}
    md = to_markdown(b, checks)
    assert "NOT FOUND" in md and "## Holding" in md
    assert to_docx(b, checks)[:2] == b"PK"  # docx is a zip file


def test_schema_has_every_section():
    props = _tool_schema()["input_schema"]["properties"]
    for key, _, _ in SECTIONS:
        assert key in props


def test_html_and_labels():
    assert html_to_text("<p>A&amp;B</p><p>C</p>") == "A&B\n\nC"
    assert opinion_label("040dissent", "Harlan") == "Dissent (Harlan)"
    assert opinion_label("020lead") == "Majority / lead opinion"


def _resp(json_data, status=200):
    r = MagicMock(status_code=status, ok=status < 400)
    r.json.return_value = json_data
    return r


def test_courtlistener_flow():
    search_json = {"results": [{"cluster_id": 1, "caseName": "Miranda v. Arizona",
                                "citation": ["384 U.S. 436"], "court": "Supreme Court of the United States",
                                "dateFiled": "1966-06-13", "absolute_url": "/opinion/1/miranda/"}]}
    cluster_json = {"sub_opinions": ["https://x/op/2/", "https://x/op/1/"]}
    op_dissent = {"type": "040dissent", "author_str": "Harlan", "html_with_citations": "<p>I dissent.</p>"}
    op_lead = {"type": "020lead", "author_str": "Warren", "html_with_citations": f"<p>{OPINION}</p>"}

    with patch("briefer.sources.requests.get",
               side_effect=[_resp(search_json), _resp(cluster_json), _resp(op_dissent), _resp(op_lead)]) as g:
        results = search_cases("384 U.S. 436", token="abc")
        assert g.call_args.kwargs["params"]["q"] == 'citation:("384 U.S. 436")'
        assert g.call_args.kwargs["headers"]["Authorization"] == "Token abc"
        src = fetch_case(results[0], token="abc")
    assert src.citation == "384 U.S. 436"
    assert src.opinions[0][0].startswith("Majority")  # lead opinion sorted first
    assert "===== DISSENT (HARLAN) =====" in src.full_text


def test_main_citation_prefers_official_reporter():
    cites = ["16 L. Ed. 2d 694", "86 S. Ct. 1602", "384 U.S. 436", "1966 U.S. LEXIS 2817"]
    assert main_citation(cites) == "384 U.S. 436"
    assert main_citation(["2012 WL 868774", "274 P.3d 516"]) == "274 P.3d 516"


def test_most_cited_result_first():
    data = {"results": [
        {"cluster_id": 1, "caseName": "Miranda v. Arizona", "citation": ["396 U.S. 868"], "citeCount": 3},
        {"cluster_id": 2, "caseName": "Miranda v. Arizona", "citation": ["384 U.S. 436"], "citeCount": 9000},
    ]}
    with patch("briefer.sources.requests.get", return_value=_resp(data)):
        results = search_cases("Miranda v. Arizona", token="abc")
    assert results[0]["citation"] == "384 U.S. 436"


def test_rate_limit_waits_and_retries():
    limited = _resp({}, status=429)
    limited.headers = {"Retry-After": "1"}
    ok = _resp({"results": []})
    with patch("briefer.sources.requests.get", side_effect=[limited, ok]) as g, \
         patch("briefer.sources.time.sleep") as sleep:
        assert search_cases("anything", token="abc") == []
    assert g.call_count == 2
    sleep.assert_called_once_with(1.0)


def test_combined_opinion_not_duplicated():
    lead = ("Majority / lead opinion (Warren)", "W" * 1000)
    dissent = ("Dissent (White)", "D" * 300)
    full = ("Combined opinion", "W" * 1000 + "D" * 300 + "H" * 400)  # also holds Harlan's dissent
    assert dedupe_combined([lead, full, dissent]) == [full]
    short = ("Combined opinion", "x" * 100)  # just a stub: keep the separate opinions
    assert dedupe_combined([lead, short, dissent]) == [lead, dissent]
    assert dedupe_combined([lead, dissent]) == [lead, dissent]


def test_timeout_is_retried():
    import requests as rq
    ok = _resp({"results": []})
    with patch("briefer.sources.requests.get", side_effect=[rq.Timeout(), ok]) as g, \
         patch("briefer.sources.time.sleep"):
        assert search_cases("anything", token="abc") == []
    assert g.call_count == 2


def test_generate_brief_uses_auto_tool_choice_and_retries():
    from types import SimpleNamespace as NS
    from briefer.brief import generate_brief
    text_reply = NS(content=[NS(type="text", text="Here is a brief...")])
    tool_reply = NS(content=[NS(type="tool_use", name="write_case_brief", input=fake_brief())])
    client = MagicMock()
    client.messages.create.side_effect = [text_reply, tool_reply]
    with patch("briefer.brief.anthropic.Anthropic", return_value=client):
        brief, truncated = generate_brief(OPINION, api_key="k")
    assert brief["case_name"] == "Miranda v. Arizona" and not truncated
    first_call = client.messages.create.call_args_list[0].kwargs
    assert first_call["tool_choice"] == {"type": "auto"}
    assert client.messages.create.call_count == 2


def test_normalize_handles_odd_shapes():
    import json
    from briefer.brief import normalize_brief
    raw = fake_brief()
    raw["facts"] = "Just a plain string."                                   # string, not object
    raw["holding"] = json.dumps({"summary": "Yes.", "quotes": ["questioning initiated by law enforcement officers after a person has been taken into custody."]})  # JSON text
    raw["issues"] = ["Issue one?", "Issue two?"]                            # list
    raw["rule"] = {"summary": "Rule.", "quotes": json.dumps(["q1", "q2"])}  # quotes as JSON text
    raw["reasoning"] = {"summary": "Why.", "quotes": "single quote"}        # quotes as a string
    del raw["procedural_history"]                                           # missing
    b = normalize_brief(json.dumps(raw))                                     # whole thing as JSON text
    assert b["facts"] == {"summary": "Just a plain string.", "quotes": []}
    assert b["holding"]["quotes"] == ["questioning initiated by law enforcement officers after a person has been taken into custody."]
    assert b["issues"]["summary"] == "Issue one?\nIssue two?"
    assert b["rule"]["quotes"] == ["q1", "q2"]
    assert b["reasoning"]["quotes"] == ["single quote"]
    assert b["procedural_history"]["summary"] == "Not provided."
    checks = verify_brief(b, OPINION, [k for k, _, _ in SECTIONS])
    assert checks["_counts"]["verified"] >= 1


def test_flat_schema_and_flat_output():
    from briefer.brief import _tool_schema, normalize_brief
    props = _tool_schema()["input_schema"]["properties"]
    assert props["facts"]["type"] == "string" and props["facts_quotes"]["type"] == "array"
    raw = {"case_name": "X", "facts": "Some facts.", "facts_quotes": ["The judgments are reversed."]}
    b = normalize_brief(raw)
    assert b["facts"] == {"summary": "Some facts.", "quotes": ["The judgments are reversed."]}
    assert b["holding"]["summary"] == "Not provided."


def test_salvages_leaked_parameter_markup():
    from briefer.brief import normalize_brief
    leaked = ('<parameter name="summary">Convicted in state court.</parameter>'
              '<parameter name="quotes">["The judgments are reversed."]</parameter>'
              '<parameter name="facts">Miranda was questioned.</parameter>'
              '<parameter name="holding">Warnings are required.</parameter>')
    b = normalize_brief({"case_name": "Miranda", "procedural_history": leaked})
    assert b["procedural_history"]["summary"] == "Convicted in state court."
    assert b["procedural_history"]["quotes"] == ["The judgments are reversed."]
    assert b["facts"]["summary"] == "Miranda was questioned."
    assert b["holding"]["summary"] == "Warnings are required."
    assert "<parameter" not in str(b)


def test_fragment_is_too_short():
    status, _ = check_quote("Two hours later, the", normalize("Two hours later, the officers emerged."))
    assert status == "too_short"
