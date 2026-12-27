from __future__ import annotations

import html as _html
import re
import urllib.parse
import urllib.request

BASE = "https://search.open.canada.ca"
CC_BASE = "https://ised-isde.canada.ca"

SECTIONS = {
    "grants": {
        "title": "Grants and Contributions",
        "host": "search.open.canada.ca",
        "home": f"{BASE}/grants/",
        "record_path": "/grants/record/",
    },
    "travel": {
        "title": "Government Travel Expenses",
        "host": "search.open.canada.ca",
        "home": f"{BASE}/travelq/",
        "record_path": "/travelq/record/",
    },
    "contracts": {
        "title": "Government Contracts (over $10,000)",
        "host": "search.open.canada.ca",
        "home": f"{BASE}/contracts/",
        "record_path": "/contracts/record/",
    },
    "ati": {
        "title": "Access to Information — Completed Requests",
        "host": "search.open.canada.ca",
        "home": f"{BASE}/ati/",
        "record_path": "/ati/record/",
    },
    "corp": {
        "title": "Federal Corporate Registry (Corporations Canada)",
        "host": "ised-isde.canada.ca",
        "home": f"{CC_BASE}/cc/lgcy/fdrlCrpSrch.html?lang=eng",
        "record_path": "fdrlCrpDtls.html",
        "method": "post",  # the registry search is a form POST; pages then GET
        "max_pages": 5,  # 20 results per page — 100 max
    },
}

MAX_PAGES = 3
PAGE_SIZE = 30

MONTHS = {}
for i, (a, f) in enumerate([
    ("Jan", "January"), ("Feb", "February"), ("Mar", "March"), ("Apr", "April"),
    ("May", "May"), ("Jun", "June"), ("Jul", "July"), ("Aug", "August"),
    ("Sep", "September"), ("Oct", "October"), ("Nov", "November"), ("Dec", "December"),
], start=1):
    MONTHS[a] = i
    MONTHS[f] = i


def _strip(fragment: str) -> str:
    text = re.sub(r"<[^>]+>", " ", fragment)
    text = _html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _fetch(url: str, timeout: int = 45, tries: int = 2) -> str:
    last: Exception | None = None
    for _ in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (CanOpener local research tool)"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read().decode("utf-8", "ignore")
            if "</html>" in body or len(body) > 20000:
                return body
            last = RuntimeError(f"short response ({len(body)} bytes)")
        except Exception as e:
            last = e
    raise last


def _fetch_post(url: str, fields: dict, timeout: int = 45, tries: int = 2) -> str:
    last: Exception | None = None
    for _ in range(tries):
        try:
            body = urllib.parse.urlencode(fields).encode()
            req = urllib.request.Request(
                url, data=body,
                headers={"User-Agent": "Mozilla/5.0 (CanOpener local research tool)",
                         "Content-Type": "application/x-www-form-urlencoded"},
            )
            with urllib.request.urlopen(req, timeout=timeout) as r:
                html = r.read().decode("utf-8", "ignore")
            if "</html>" in html:
                return html
            last = RuntimeError(f"short response ({len(html)} bytes)")
        except Exception as e:
            last = e
    raise last


def _corp_field(html: str, label: str) -> str:
    m = re.search(label + r":\s*(.*?)\s*</span>", html, re.S)
    return _strip(m.group(1)) if m else ""


def _parse_cc_cards(html: str) -> list[dict]:
    cards: list[dict] = []
    for block in re.findall(r'<li class="pad-md row brdr-tp[^"]*">.*?</li>', html, re.S):
        a = re.search(r'<a href="([^"]*fdrlCrpDtls[^"]*)"[^>]*title="([^"]*)"[^>]*>(.*?)</a>', block, re.S)
        if not a:
            continue
        href = urllib.parse.unquote(a.group(1)).split("?")[0]
        corp_number = _strip(a.group(2))
        parts = re.split(r"<br\s*/?>", a.group(3))
        name_en = _strip(parts[0])
        name_fr = _strip(parts[1]) if len(parts) > 1 else ""
        fields = {
            "Status": _corp_field(block, "Status"),
            "Corporation number": corp_number,
            "Business number": _corp_field(block, "Business Number"),
        }
        if name_fr and name_fr != name_en:
            fields["Name (fr)"] = name_fr
        cards.append(
            {
                "record_id": corp_number or href.rsplit("=", 1)[-1],
                "title": name_en,
                "fields": fields,
                "amount": None,
                "date": None,
                "url": f"{CC_BASE}/cc/lgcy/{href}",
            }
        )
    return cards


def _cc_next_page(html: str) -> str | None:
    m = re.search(r'<a rel="next" href="([^"]+)">', html)
    if not m:
        return None
    return urllib.parse.unquote(_html.unescape(m.group(1)))


def _generic_kv(content: str) -> dict[str, str]:
    kv: dict[str, str] = {}
    for label, value in re.findall(r"<strong>([^<]{2,50})</strong>(.*?)(?=<strong>|<div class=\"row\"|$)", content, re.S):
        label = _strip(label).rstrip(":").strip()
        value = _strip(value)
        if label and value and label not in kv:
            kv[label] = value
    return kv


def _money(blob: str) -> float | None:
    am = re.search(r"\$\s?(\d[\d,]*(?:\.\d{1,2})?)", blob)
    return float(am.group(1).replace(",", "")) if am else None


def _iso_date(blob: str) -> str | None:
    dm = re.search(r"([12]\d{3})-\d{2}-\d{2}", blob)
    if dm:
        return dm.group(0)
    dm = re.search(r"([A-Z][a-z]{2,8}) (\d{1,2}), (\d{4})", blob)
    if dm and dm.group(1) in MONTHS:
        return f"{dm.group(3)}-{MONTHS[dm.group(1)]:02d}-{int(dm.group(2)):02d}"
    return None


def _parse_cards(section: str, html: str) -> list[dict]:
    meta = SECTIONS[section]
    parts = re.split(r'href="(?P<u>' + re.escape(meta["record_path"]) + r'[^"]*)"', html)
    cards: list[dict] = []
    for i in range(1, len(parts), 2):
        if i + 1 >= len(parts):
            break
        url = urllib.parse.unquote(parts[i]).split("?")[0]
        content = parts[i + 1]

        # title
        title = ""
        for frag in re.findall(r"<h[34][^>]*>(.*?)</h[34]>", content, re.S):
            cand = _strip(frag)
            if cand and not re.fullmatch(r"[$\d,.\s]+", cand):
                title = cand
                break
        if not title:
            m = re.match(r">\s*<strong>(.*?)</strong>", content, re.S)
            if m:
                title = _strip(m.group(1))
        if not title:
            m = re.search(r"<a[^>]*>\s*<strong>(.*?)</strong>", content, re.S)
            if m:
                title = _strip(m.group(1))
        if not title:
            m = re.search(r"<p[^>]*>(.*?)</p>", content, re.S)
            if m:
                title = _strip(m.group(1))

        if section == "grants" and "Agreement" in _generic_kv(content):
            title = _generic_kv(content)["Agreement"]
        fields = _generic_kv(content)
        blob = " ".join([title, *fields.values()])
        amount = _money(content)
        date = _iso_date(content)

        if section == "travel":
            for label, value in re.findall(r'<div class="col-md-4[^"]*">\s*([^<]{2,40}?)\s*:</div>\s*<div class="col-md-8[^"]*">(.*?)</div>', content, re.S):
                label = _strip(label).rstrip(":").strip()
                value = _strip(value)
                if label and value:
                    fields[label] = value
            if "Reference No" in fields:
                fields["Reference No"] = fields["Reference No"]
            date = _iso_date(" ".join([title, *fields.values()]))
            if not date:
                dm = re.search(r"([A-Z][a-z]{2,8}) (\d{1,2}), (\d{4})", content)
                if dm and dm.group(1) in MONTHS:
                    date = f"{dm.group(3)}-{MONTHS[dm.group(1)]:02d}-{int(dm.group(2)):02d}"
        elif section == "ati":
            m = re.search(r'<div class="col-md-9">\s*([^<]{4,120})\s*</div>', content)
            if m:
                fields["Organization"] = _strip(m.group(1))
            m = re.search(r"([A-Z][a-z]{2,8}) (\d{4})", content)
            if m and m.group(1) in MONTHS:
                date = f"{m.group(2)}-{MONTHS[m.group(1)]:02d}-01"
            blob = " ".join([title, *fields.values()])
        elif section == "contracts":
            # the card is split at the supplier link, so its first <h3> is the
            # supplier; "Organization" is the government institution the
            # contract sits in
            m = re.search(r"<h3>(.*?)</h3>", content, re.S)
            if m:
                s = _strip(m.group(1))
                if s and not re.fullmatch(r"[$\d,.\s]+", s):
                    fields["Supplier"] = s
            if fields.get("Work Description"):
                title = fields["Work Description"]

        cards.append(
            {
                "record_id": url.rsplit("/", 1)[-1],
                "title": title,
                "fields": fields,
                "amount": amount,
                "date": date,
                "url": BASE + url,
            }
        )
    return cards


def _cc_query_fields(query: str) -> dict:
    """Route the query to the right registry field: corp number, business
    number, or name."""
    q = query.strip()
    if re.fullmatch(r"\d{6}-\d", q) or re.fullmatch(r"\d{9,10}", q):
        return {"corpName": "", "corpNumber": q, "busNumber": ""}
    if re.fullmatch(r"\d{9}RC\d{4}", q, re.I):
        return {"corpName": "", "corpNumber": "", "busNumber": q}
    return {"corpName": q, "corpNumber": "", "busNumber": ""}


def live_search(section: str, query: str, max_pages: int = MAX_PAGES) -> list[dict]:
    if section not in SECTIONS:
        raise ValueError(f"unknown live section: {section}")
    meta = SECTIONS[section]
    max_pages = min(max_pages, meta.get("max_pages", MAX_PAGES)) if meta.get("max_pages") else max_pages
    seen: set[str] = set()
    out: list[dict] = []
    next_url: str | None = None
    for page in range(1, max_pages + 1):
        if section == "corp":
            if page == 1:
                html = _fetch_post(meta["home"], _cc_query_fields(query))
            else:
                if not next_url:
                    break
                html = _fetch(next_url)
            cards = _parse_cc_cards(html)
            next_url = _cc_next_page(html)
            if next_url and not next_url.startswith("http"):
                next_url = f"{CC_BASE}/cc/lgcy/fdrlCrpSrch.html{next_url}"
        else:
            url = f"{meta['home']}?search_text={urllib.parse.quote(query)}&page={page}"
            cards = _parse_cards(section, _fetch(url))
        if not cards:
            break
        fresh = 0
        for c in cards:
            if c["record_id"] in seen:
                continue
            seen.add(c["record_id"])
            out.append(c)
            fresh += 1
        if fresh == 0:
            break
    return out[: PAGE_SIZE * max_pages]


def entities_for(section: str, card: dict) -> list[tuple[str, str, str]]:
    """(norm, raw, role) tuples from a live card. Best-effort per section."""
    f = card["fields"]
    out: list[tuple[str, str, str]] = []

    def add(raw: str, role: str):
        raw = (raw or "").strip()
        if raw and len(raw) > 2 and not re.fullmatch(r"[$\d,.\s]+", raw):
            out.append((raw.upper(), raw, role))

    if section == "grants":
        for k in ("Recipient", "Bénéficiaire"):
            if k in f:
                add(f[k], "recipient")
        for k in ("Organization", "Organisation"):
            if k in f:
                add(f[k], "institution")
        for k in ("Program Name", "Programme"):
            if k in f:
                add(f[k], "program")
    elif section == "travel":
        if card["title"]:
            add(card["title"], "traveller")
        for k in ("Organization", "Organisation"):
            if k in f:
                add(f[k], "institution")
    elif section == "contracts":
        if f.get("Supplier"):
            add(f["Supplier"], "supplier")
        for k in ("Organization", "Organisation"):
            if k in f:
                add(f[k], "institution")
    elif section == "ati":
        for k in ("Organization", "Organisme"):
            if k in f:
                add(f[k], "institution")
    elif section == "corp":
        if card["title"]:
            add(card["title"], "corporation")
        if f.get("Name (fr)"):
            add(f["Name (fr)"], "corporation")
    return out
