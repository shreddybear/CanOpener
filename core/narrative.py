"""Record narratives — plain-language report copy, built only from the record.

Rules (the owner's spec):
  - Every sentence is assembled from fields on the record itself. Nothing is
    invented, estimated, or borrowed from outside — a missing fact drops its
    clause, it is never padded with a guess.
  - The source's own words (descriptions, statements, transcripts, subject
    lines) are carried through VERBATIM under their own headings, in full,
    not paraphrased. Multi-paragraph fields arrive as paragraphs.
  - Where the structured fields support a sentence ("X paid Y $Z for W on D"),
    one is composed. Composition from facts, no fabrication.
  - Every other published field on the record is carried into the report as a
    detail line — nothing the source published is left out.

Pluggable: NarrativeProvider is the seam. Any provider (including a future
LLM-assisted one, offered as an option) implements generate() and registers
in PROVIDERS; the deterministic provider is the default and needs no
network, key, or model.
"""
from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass, field


def _num(v):
    """Parse a number out of a field that may hold a plain number or a
    formatted string ('63,306,778.00'); None when it is not one."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace(",", "").replace("$", "").replace("%", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def _money(v) -> str:
    n = _num(v)
    if n is None:
        return ""
    if n == 0:
        return ""
    sign = "-" if n < 0 else ""
    return f"{sign}${abs(n):,.0f}"


def _date(v) -> str:
    if not v:
        return ""
    s = str(v)[:10]
    try:
        return _dt.date.fromisoformat(s).strftime("%d %b %Y")
    except ValueError:
        return s


def _first(mentions, *roles) -> str:
    for role in roles:
        for m in mentions or []:
            if m.get("role") == role and m.get("entity_raw"):
                return str(m["entity_raw"])
    return ""


def _first_type(mentions, etype) -> str:
    for m in mentions or []:
        if m.get("entity_type") == etype and m.get("entity_raw"):
            return str(m["entity_raw"])
    return ""


def _all(mentions, role) -> list:
    out = []
    for m in mentions or []:
        if m.get("role") == role and m.get("entity_raw"):
            v = str(m["entity_raw"])
            if v not in out:
                out.append(v)
    return out


def _text(v):
    """Verbatim text: str, or a list of strings (paragraphs). Empty otherwise."""
    if isinstance(v, str):
        return v.strip()
    if isinstance(v, list):
        parts = [str(x).strip() for x in v if isinstance(x, (str, int, float)) and str(x).strip()]
        return "\n\n".join(parts)
    return ""


def _clean(v):
    """Null out the nothing-values the sources publish (NaN, 'nan', 'NA',
    empty). A record field with nothing in it must read as missing, not as
    the word 'nan'."""
    if v is None:
        return None
    if isinstance(v, float) and v != v:
        return None
    if isinstance(v, str):
        s = v.strip()
        if s.lower() in ("nan", "none", "null", "na", "n/a", "-"):
            return None
        return s
    if isinstance(v, list):
        return [x for x in (_clean(i) for i in v) if x is not None]
    return v


def _e(extra) -> dict:
    if not isinstance(extra, dict):
        return {}
    return {k: _clean(v) for k, v in extra.items()}


def _sent(parts: list) -> str:
    s = " ".join(str(p) for p in parts if p)
    return s + "." if s and not s.endswith((".", "?", "!")) else s


def _f(**kw) -> list:
    """(label, value) facts, dropping the empty ones."""
    return [(k, str(v)) for k, v in kw.items() if v not in (None, "")]


def _pretty_key(k: str) -> str:
    return str(k).replace("_", " ").replace("-", " ").strip().upper()


@dataclass
class Narrative:
    lead: str
    facts: list = field(default_factory=list)      # (LABEL, value)
    sections: list = field(default_factory=list)   # (HEADING, verbatim text)
    details: list = field(default_factory=list)    # (LABEL, value) — every other
    provider: str = ""                             #   published field, kept
                                                   #   so nothing is lost

    def as_dict(self) -> dict:
        return {
            "lead": self.lead,
            "facts": [list(f) for f in self.facts],
            "sections": [list(s) for s in self.sections],
            "details": [list(d) for d in self.details],
            "provider": self.provider,
        }


class NarrativeProvider:
    """The seam: anything that can turn a record + its mentions into a
    Narrative. The deterministic provider is the default; an LLM-assisted
    provider would implement the same interface and be selectable per
    record (an option, never silent)."""

    name = "base"

    def generate(self, rec: dict, mentions: list) -> Narrative:
        raise NotImplementedError


class DeterministicProvider(NarrativeProvider):
    name = "deterministic"

    # extra keys the source builder renders itself, kept out of the
    # generic detail pass
    SELF_RENDERED = {
        "grants": ("amendment_history",),
        "contracts": ("amendment_history",),
    }

    # verbatim text carried into the report, per source: (HEADING, extra key)
    VERBATIM = {
        "grants": [
            ("PUBLISHED DESCRIPTION", "description"),
            ("PROGRAM PURPOSE", "program_purpose"),
            ("EXPECTED RESULTS", "expected_results"),
            ("ADDITIONAL INFORMATION", "additional_information"),
        ],
        "crtc": [("SUBJECT", "subject"), ("FULL TEXT", "content")],
        "hansard": [("STATEMENT", "content")],
        "committee_evidence": [("TRANSCRIPT", "content")],
        "news": [("SUMMARY", "summary")],
        "ogc_catalog": [("DESCRIPTION", "description")],
        "statscan": [("DESCRIPTION", "description")],
        "lobbying_mcr": [("SUBJECT DETAILS", "subject_details")],
        "bills": [("LONG TITLE", "long_title")],
        "intl_obligations": [("DESCRIPTION", "description")],
    }

    def generate(self, rec: dict, mentions: list) -> Narrative:
        sid = (rec.get("source_id") or "").strip()
        fn = getattr(self, "_t_" + sid.replace("-", "_"), None)
        n = fn(rec, mentions) if callable(fn) else self._t_default(rec, mentions)
        extra = _e(rec.get("extra"))
        used = {key for _, key in self.VERBATIM.get(sid, [])} | set(self.SELF_RENDERED.get(sid, ()))
        for heading, key in self.VERBATIM.get(sid, []):
            v = _text(extra.get(key))
            if v and v not in (n.lead or ""):
                n.sections.append((heading, v))
        for k, v in extra.items():
            if k in used:
                continue
            if isinstance(v, str):
                if v.strip():
                    n.details.append((_pretty_key(k), v.strip()))
            elif isinstance(v, list) and v:
                n.details.append((_pretty_key(k), _text(v) or ", ".join(str(x) for x in v)))
            elif isinstance(v, dict) and v:
                n.details.append((_pretty_key(k), "; ".join(f"{a}: {b}" for a, b in v.items() if b not in (None, ""))))
            elif v is not None and v != "":
                n.details.append((_pretty_key(k), str(v)))
        n.provider = self.name
        return n

    # ---- per-source composition (facts only) ----

    def _t_elections(self, rec, mentions):
        e = _e(rec.get("extra"))
        who = _first(mentions, "contributor", "contributor_organization")
        party = _first(mentions, "party") or str(e.get("party") or "")
        amount = _money(rec.get("amount"))
        noncash = _money(e.get("non_monetary_amount"))
        where = ", ".join(str(x) for x in [e.get("contributor_type"),
                                           e.get("contributor_city"),
                                           e.get("contributor_province")] if x)
        lead = _sent([
            who or "A contributor",
            f"({where})" if where else "",
            f"contributed {amount}" if amount else ("contributed non-cash benefits" if noncash else "contributed"),
            (f" valued at {noncash}" if noncash and not amount else ""),
            f"to {party}" if party else "",
            f"for the {e['electoral_event']}" if e.get("electoral_event") else "",
            f"in {e['electoral_district']}" if e.get("electoral_district") else "",
        ])
        return Narrative(
            lead=lead,
            facts=_f(DATE=_date(rec.get("record_date")),
                     DISTRICT=e.get("electoral_district"),
                     EVENT=e.get("electoral_event"),
                     REPORT=e.get("financial_report"),
                     LEADERSHIP_CONTESTANT=e.get("leadership_contestant")),
        )

    def _t_grants(self, rec, mentions):
        e = _e(rec.get("extra"))
        recip = _first(mentions, "recipient") or _first_type(mentions, "org")
        dept = str(e.get("owner_org_title") or "")
        amount = _money(rec.get("amount"))
        lead = _sent([
            dept,
            f"gave {recip}" if recip else "gave a recipient",
            f"{amount} under {e['program']}" if e.get("program") else (amount or "an award"),
        ])
        n = Narrative(
            lead=lead,
            facts=_f(DATE=_date(rec.get("record_date")),
                     RECIPIENT_TYPE=e.get("recipient_type"),
                      AGREEMENT=" ".join(str(x) for x in [e.get("agreement_type"),
                                                          f"no. {e['agreement_number']}" if e.get("agreement_number") else ""] if x),
                     AGREEMENT_END=_date(e.get("agreement_end_date")),
                     COUNTRY=e.get("recipient_country")),
        )
        hist = e.get("amendment_history") or []
        if len(hist) > 1:
            last = hist[-1]
            n.facts.append(("AMENDED", " ".join(
                x for x in [
                    f"{len(hist) - 1} time" + ("" if len(hist) - 1 == 1 else "s"),
                    f"last on {_date(last.get('amendment_date'))}" if _date(last.get("amendment_date")) else "",
                ] if x
            )))
            lines = []
            for h in hist:
                label = (f"Amendment {h.get('amendment_number')}"
                         if h.get("amendment_number") not in (None, "", "0") else "Original")
                bits = [x for x in [
                    _date(h.get("amendment_date")) or _date(h.get("agreement_start_date")),
                    _money(h.get("agreement_value")),
                    f"ends {_date(h.get('agreement_end_date'))}" if _date(h.get("agreement_end_date")) else "",
                ] if x]
                if bits:
                    lines.append(f"{label}: " + ", ".join(bits))
            if lines:
                n.details.append(("AMENDMENT HISTORY", "  ".join(lines)))
        return n

    def _t_contracts(self, rec, mentions):
        e = _e(rec.get("extra"))
        sup = _first(mentions, "supplier") or _first_type(mentions, "org")
        dept = _first(mentions, "contracting_department", "department", "institution")
        amount = _money(rec.get("amount"))
        lead = _sent([
            dept or "A government department",
            f"awarded {sup}" if sup else "awarded a supplier",
            f"a {e['instrument_type']} contract" if e.get("instrument_type") else "a contract",
            f"worth {amount}" if amount else "",
            f"for {e['unspsc_description']}" if e.get("unspsc_description") else "",
        ])
        n = Narrative(
            lead=lead,
            facts=_f(STATUS=e.get("status"),
                     START=_date(e.get("contract_start")),
                     END=_date(e.get("contract_end")),
                     TOTAL_AS_FILED=_money(e.get("total_contract_value")) or e.get("total_contract_value"),
                     CATEGORY=e.get("procurement_category")),
        )
        hist = e.get("amendment_history") or []
        if len(hist) > 1:
            last = hist[-1]
            n.facts.append(("AMENDED", " ".join(
                x for x in [
                    f"{len(hist) - 1} time" + ("" if len(hist) - 1 == 1 else "s"),
                    f"last on {_date(last.get('amendment_date'))}" if _date(last.get("amendment_date")) else "",
                ] if x
            )))
        return n

    def _t_contracts_pd(self, rec, mentions):
        e = _e(rec.get("extra"))
        buyer = str(e.get("buyer") or "") or _first(mentions, "institution", "department")
        desc = str(e.get("description") or "")
        orig = _money(e.get("original_value"))
        amend = _money(e.get("amendment_value"))
        lead = _sent([
            buyer or "A government buyer",
            f"contracted {desc}" if desc else "recorded a contract",
            f"originally {orig}" if orig else "",
            f"({amend} amendment)" if amend else "",
        ])
        return Narrative(
            lead=lead,
            facts=_f(PERIOD=" to ".join(x for x in [_date(e.get("contract_period_start")),
                                                   _date(e.get("delivery_date"))] if x),
                     REPORTING_PERIOD=e.get("reporting_period"),
                     VENDOR_COUNTRY=e.get("country_of_vendor"),
                     ECONOMIC_OBJECT=e.get("economic_object_code")),
        )

    def _t_lobbying_reg(self, rec, mentions):
        e = _e(rec.get("extra"))
        reg = _first(mentions, "registrant")
        client = _first(mentions, "client") or str(e.get("client") or "")
        lead = _sent([
            reg or "A lobbyist",
            "is registered as a lobbyist",
            f"representing {client}" if client else "",
            f"until {_date(e.get('end_date'))}" if e.get("end_date") else "",
        ])
        return Narrative(lead=lead, facts=_f(GOV_FUNDED=e.get("gov_funded")))

    def _t_lobbying_mcr(self, rec, mentions):
        e = _e(rec.get("extra"))
        reg = _first(mentions, "registrant")
        client = _first(mentions, "client", "client_organization")
        inst = _first(mentions, "institution")
        lead = _sent([
            reg or "A lobbyist",
            "reported a communication",
            f"to {inst}" if inst else "",
            f"on behalf of {client}" if client else "",
            f"on {_date(e.get('posted_date') or rec.get('record_date'))}",
        ])
        return Narrative(lead=lead, facts=_f(POSTED=_date(e.get("posted_date")),
                                             REGISTRANT_NO=e.get("registrant_number")))

    def _t_hansard(self, rec, mentions):
        e = _e(rec.get("extra"))
        sp = _first(mentions, "speaker", "person")
        party = str(e.get("party") or "")
        lead = _sent([
            f"{sp} ({party})" if sp and party else (sp or "A member"),
            "spoke in the House of Commons",
            f"on {e['subject']}" if e.get("subject") else "",
            f"sitting {e['sitting']}" if e.get("sitting") else "",
        ])
        return Narrative(lead=lead, facts=_f(DATE=_date(rec.get("record_date")),
                                             PARLIAMENT=" ".join(str(x) for x in [e.get("parliament"),
                                                                                  e.get("session")] if x)))

    def _t_bills(self, rec, mentions):
        e = _e(rec.get("extra"))
        title = str(rec.get("title") or "").strip()
        ref = str(rec.get("source_ref") or "")
        bill = title.split(":", 1)[0].strip() or (ref.split(":")[-1] if ref else "Bill")
        stage = str(e.get("stage") or "")
        assent = e.get("royal_assent")
        readings = [(_label, _date(v)) for _label, v in self._readings(e) if v]
        if assent:
            tail = f"on {_date(assent)}" if str(stage).lower() == "royal assent" else f"royal assent on {_date(assent)}"
        elif stage:
            tail = f"({readings[-1][1]})" if readings else ""
        else:
            tail = f"latest: {readings[-1][0].lower()} on {readings[-1][1]}" if readings else ""
        lead = _sent([
            f"{bill}" if bill else "A bill",
            f"is at {stage}" if stage else "",
            tail,
        ])
        facts = _f(SESSION=e.get("parliament_session"), STATUS=e.get("status"))
        for label, v in self._readings(e):
            if v:
                facts.append((label, _date(v)))
        return Narrative(lead=lead, facts=facts)

    @staticmethod
    def _readings(e):
        order = [
            ("HOUSE FIRST READING", "house_first_reading"),
            ("HOUSE SECOND READING", "house_second_reading"),
            ("HOUSE THIRD READING", "house_third_reading"),
            ("SENATE FIRST READING", "senate_first_reading"),
            ("SENATE SECOND READING", "senate_second_reading"),
            ("SENATE THIRD READING", "senate_third_reading"),
            ("ROYAL ASSENT", "royal_assent"),
        ]
        return [(label, e.get(key)) for label, key in order]

    def _t_travel(self, rec, mentions):
        e = _e(rec.get("extra"))
        trav = _first(mentions, "traveller")
        amount = _money(rec.get("amount"))
        start, end = _date(rec.get("record_date")), _date(e.get("end_date"))
        span = f"from {start}" if start else ""
        if start and end and end != start:
            span += f" to {end}"
        lead = _sent([
            f"{trav} ({e['traveller_title']})" if trav and e.get("traveller_title") else (trav or "A public servant"),
            f"travelled to {e['destination']}" if e.get("destination") else "travelled",
            span,
            f"for {e['purpose']}" if e.get("purpose") else "",
        ])
        return Narrative(lead=lead, facts=_f(TOTAL=amount, AIRFARE=_money(e.get("airfare")),
                                             LODGING=_money(e.get("lodging")),
                                             MEALS=_money(e.get("meals")),
                                             OTHER_TRANSPORT=_money(e.get("other_transport")),
                                             OTHER_EXPENSES=_money(e.get("other_expenses"))))

    def _t_crtc(self, rec, mentions):
        e = _e(rec.get("extra"))
        kind = str(e.get("crtc_type") or e.get("doc_type") or "")
        num = str(e.get("document_number") or "")
        lead = _sent([
            f"CRTC {kind}" if kind else "CRTC document",
            num,
            f"({e['language']})" if e.get("language") else "",
            f"on {_date(rec.get('record_date'))}" if rec.get("record_date") else "",
        ])
        return Narrative(lead=lead, facts=_f(NO=num, LANGUAGE=e.get("language")))

    def _t_committee_evidence(self, rec, mentions):
        e = _e(rec.get("extra"))
        wit = _all(mentions, "witness")
        sess = str(e.get("session") or "")

        def _ord(n: int) -> str:
            return {1: "st", 2: "nd", 3: "rd"}.get(n, "th")

        if len(sess) == 3 and sess.isdigit():
            sess_txt = (f"{sess[0]}{_ord(int(sess[0]))} Parliament "
                        f"{sess[2]}{_ord(int(sess[2]))} Session")
        else:
            sess_txt = sess
        lead = _sent([
            f"Evidence {e.get('evidence_number') or ''}".strip(),
            f"before {e.get('committee') or 'a committee'}" if e.get("committee") else "",
            f"({sess_txt})" if sess_txt else "",
            f"{len(wit)} witness{'es' if len(wit) != 1 else ''}" + (f": {wit[0]}" + (f" and {len(wit)-1} more" if len(wit) > 1 else "") if wit else "") if wit else "",
            f"on {_date(rec.get('record_date'))}" if rec.get("record_date") else "",
        ])
        return Narrative(lead=lead, facts=_f(COMMITTEE=e.get("committee"),
                                             EVIDENCE_NO=e.get("evidence_number")))

    def _t_committee_meetings(self, rec, mentions):
        e = _e(rec.get("extra"))
        lead = _sent([
            str(rec.get("title") or "").strip(),
            f"status: {e['status']}" if e.get("status") else "",
        ])
        return Narrative(lead=lead, facts=_f(END=_date(e.get("end")),
                                             STATUS=e.get("status"),
                                             VIDEO=e.get("video_url")))

    def _t_estimates(self, rec, mentions):
        e = _e(rec.get("extra"))
        title = str(rec.get("title") or "").strip()
        subject = title.split(":", 1)[-1].strip() if ":" in title else title
        vintages = {}
        for k, v in e.items():
            n = _num(v)
            if n is not None:
                vintages[str(k)] = n
        years = sorted({k.split(" ", 1)[0] for k in vintages if " " in k})
        sentences = [f"{subject or 'Estimate'}:" if subject else "Estimate:"]
        if vintages:
            sentences.append("Published figures — "
                             + "; ".join(f"{k}: {_money(v)}" for k, v in list(vintages.items())[:4])
                             + ".")
        # variance sentence: arithmetic on the record's own numbers
        for y in years:
            main = vintages.get(f"{y} Main Estimates")
            tod = vintages.get(f"{y} Estimates To Date")
            if main and main != 0 and tod is not None:
                sentences.append(f"Spending to date for {y} ({_money(tod)}) is "
                                 f"{tod / main * 100:.0f}% of its main estimate ({_money(main)}).")
                break
        return Narrative(lead=" ".join(sentences), facts=_f(FISCAL_YEAR=str(rec.get("record_date"))[:4]))

    def _t_intl_loans(self, rec, mentions):
        e = _e(rec.get("extra"))
        amount = _money(rec.get("amount"))
        lead = _sent([
            f"{e.get('dept') or 'The government'}",
            f"{e.get('type_detail') or 'loan'} to {e['country']}" if e.get("country") else (e.get("type_detail") or "loan"),
            f"of {amount}" if amount else "",
            f"FY{e.get('fy')}" if e.get("fy") else "",
        ])
        return Narrative(lead=lead, facts=_f(TERMS=e.get("terms"), SEGMENT=e.get("segment")))

    def _t_intl_obligations(self, rec, mentions):
        e = _e(rec.get("extra"))
        amount = _money(rec.get("amount"))
        lead = _sent([
            f"{e.get('dept') or 'The government'} obligation:",
            e.get("obligation"),
            f"{amount} {e.get('units') or ''}".strip() if amount else "",
            f"FY{e.get('fy')}" if e.get("fy") else "",
        ])
        return Narrative(lead=lead, facts=_f(PORTFOLIO=e.get("portfolio"), CATEGORY=e.get("category")))

    def _t_intl_assistance(self, rec, mentions):
        e = _e(rec.get("extra"))
        amount = _money(rec.get("amount"))
        lead = _sent([
            f"International assistance, FY{e.get('fiscal_year') or str(rec.get('record_date'))[:4]}",
            f"to {e.get('country')}" if e.get("country") else "",
            f"under {e.get('program')}" if e.get("program") else "",
            amount,
        ])
        return Narrative(lead=lead, facts=_f(CONTINENT=e.get("continent"), CHANNEL=e.get("channel")))

    def _t_spend(self, rec, mentions):
        e = _e(rec.get("extra"))
        amount = _money(rec.get("amount"))
        lead = _sent([
            e.get("department"),
            e.get("type"),
            f"FY{e.get('fiscal_year')}" if e.get("fiscal_year") else "",
            amount,
        ])
        return Narrative(lead=lead)

    def _t_debt_charges(self, rec, mentions):
        e = _e(rec.get("extra"))
        chain = " / ".join(str(e.get(f"debt_type{i}")) for i in range(1, 5) if e.get(f"debt_type{i}"))
        lead = _sent([
            f"Debt instrument {e.get('instrument')}" if e.get("instrument") else "Debt instrument",
            chain,
            f"principal {_money(e.get('principal_amount'))}" if _money(e.get("principal_amount")) else "",
            f"interest {_money(e.get('interest_amount'))}" if _money(e.get("interest_amount")) else "",
            f"at {e.get('rate') or ''}".strip(),
        ])
        return Narrative(lead=lead, facts=_f(FY=e.get("fy"), CURRENCY=e.get("currency")))

    def _t_ogc_catalog(self, rec, mentions):
        return self._t_statscan(rec, mentions)

    def _t_statscan(self, rec, mentions):
        e = _e(rec.get("extra"))
        lead = _sent([
            f"Dataset — {rec.get('title') or ''}".strip(" —"),
            f"({e.get('organization')})" if e.get("organization") else "",
            f"modified {_date(e.get('modified'))}" if e.get("modified") else "",
        ])
        res = e.get("resources")
        facts = _f(CREATED=_date(e.get("created")))
        if isinstance(res, (list, str)) and res:
            facts.append(("RESOURCES", _text(res) or str(res)))
        return Narrative(lead=lead, facts=facts)

    def _t_news(self, rec, mentions):
        e = _e(rec.get("extra"))
        t = str(rec.get("title") or "")
        outlet = e.get("outlet")
        if outlet and t.lower().startswith(str(outlet).lower()):
            t = t[len(str(outlet)):].lstrip(": -–")
        lead = _sent([
            f"{outlet}: {t}" if outlet else t,
            f"on {_date(rec.get('record_date'))}" if rec.get("record_date") else "",
        ])
        return Narrative(lead=lead)

    def _t_ati(self, rec, mentions):
        e = _e(rec.get("extra"))
        lead = _sent([
            f"Access to Information request {e.get('request_number')}" if e.get("request_number") else "Access to Information request",
            f"({e.get('year')})" if e.get("year") else "",
            f"held by {e.get('owner_org_title')}" if e.get("owner_org_title") else "",
            f"— {e.get('disposition')}" if e.get("disposition") else "",
            f"{e.get('pages')} pages" if e.get("pages") else "",
        ])
        return Narrative(lead=lead)

    def _t_elections_results(self, rec, mentions):
        e = _e(rec.get("extra"))
        votes = _num(e.get("votes"))
        lead = _sent([
            str(rec.get("title") or "Electoral result").strip(),
            f"received {votes:,.0f} votes" if votes else "",
        ])
        return Narrative(lead=lead)

    def _t_corp(self, rec, mentions):
        e = _e(rec.get("extra"))
        lead = _sent([
            str(rec.get("title") or "A corporation"),
            f"(corporate no. {e.get('Corporation number')})" if e.get("Corporation number") else "",
            f"status: {e.get('Status')}" if e.get("status") or e.get("Status") else "",
        ])
        return Narrative(lead=lead)

    def _t_briefing_notes(self, rec, mentions):
        e = _e(rec.get("extra"))
        lead = _sent([
            f"Briefing note — {rec.get('title') or ''}".strip(" —"),
            f"from {e.get('owner_org')}" if e.get("owner_org") else "",
            f"to {e.get('addressee')}" if e.get("addressee") else "",
        ])
        return Narrative(lead=lead, facts=_f(ACTION_REQUIRED=e.get("action_required")))

    def _t_default(self, rec, mentions):
        amount = _money(rec.get("amount"))
        lead = _sent([
            str(rec.get("title") or "Record"),
            f"({rec.get('source_id')})" if rec.get("source_id") else "",
            f"on {_date(rec.get('record_date'))}" if rec.get("record_date") else "",
            amount,
        ])
        facts = _f(AMOUNT=amount, REF=rec.get("source_ref"))
        return Narrative(lead=lead, facts=facts)


PROVIDERS: dict = {DeterministicProvider().name: DeterministicProvider()}


def register_provider(p: NarrativeProvider) -> None:
    """Plug in an alternative provider (e.g. an LLM-assisted one, offered as
    an option). It must implement generate(rec, mentions) -> Narrative."""
    PROVIDERS[p.name] = p


def narrative(rec: dict, mentions: list, provider: str = None) -> Narrative:
    p = PROVIDERS.get(provider or "deterministic", PROVIDERS["deterministic"])
    return p.generate(rec, mentions)
