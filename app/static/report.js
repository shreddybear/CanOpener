/* CanOpener report — a pumped-out government record report.
   Canvas-rendered "official sheet of record": paper sheet, ink + flag-red
   accents, masthead with a date stamp, identity strip, rule-separated
    sections, provenance stamp, footer with the theme colour. Zoom, highlight
    (rectangle/circle/color/undo/clear), layout modes (Balanced / Who / Money /
    Evidence — modes reorder + emphasize, non-focus sections fade), copy image,
    copy as text, print / save as PDF, and a native PNG save in the desktop
    window (browser download in a plain browser). No external libraries. */
(function () {
  "use strict";

  const W = 900;         // sheet width
  const M = 36;          // outer margin
  const PAPER = "#f7f4ee";
  const PAPER2 = "#efe9df";
  const INK = "#1b2434";
  const INK2 = "#45516b";
  const RED = "#c8341f";
  const LINE = "#d9d2c2";
  const DIMT = "#8a8272";
  const FONT = "'Segoe UI','Helvetica Neue',Arial,sans-serif";
  const MONO = "Consolas,'Liberation Mono',Menlo,monospace";

  let st = null;         // {rec, layout, mode, zoom, color, shapes, drawing}
  let cacheCv = null;    // offscreen bitmap of the sheet, at zoomed pixel size
  let cacheValid = false;
  let rafPending = false;

  function $(id) { return document.getElementById(id); }
  function money(v) {
    if (v == null) return "—";
    return "$" + (+v).toLocaleString("en-CA", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  // humanize a raw field key by rule, not a list: separators to spaces,
  // sentence case ("reporting_period" -> "Reporting period")
  function humanizeKey(k) {
    const s = String(k).replace(/[_-]+/g, " ").trim();
    if (!s) return "";
    return s.split(/\s+/).map((w, i) =>
      i === 0 ? w.charAt(0).toUpperCase() + w.slice(1).toLowerCase() : w.toLowerCase()
    ).join(" ");
  }
  // a number (or numeric string) in a field that is not a plain counter
  // reads as currency; counters (pages, votes, *_number, …) pass through
  const NONMONEY_KEY = /^(pages?|months?|votes?|naics|rate$|units$|\w+numbers?|\w*count$|\w*index$|\w*year$|fy$|parliament$|session$|sittings?$|\w*readings?|\w*codes?|\w*ids?)$/i;
  function moneyShow(key, v) {
    if (typeof v === "boolean" || v == null || v === "") return null;
    const s = String(v).replace(/[$,\s%]/g, "");
    if (!/^-?\d+(\.\d+)?$/.test(s)) return null;
    if (NONMONEY_KEY.test(String(key).replace(/[\s_-]+/g, ""))) return null;
    return money(Number(s));
  }
  // the fold's comparison flags are not shown as sentences while their
  // wording is undecided; the two figures they compare keep their labels
  const HIDDEN_FLAG = new Set(["department_figures_disagree", "possible_keying_error"]);
  // one [label, value] pair per extra field; null = the field never shows
  function extraItem(k, v) {
    if (k === "amendment_history" || k === "content" || HIDDEN_FLAG.has(k)) return null;
    if (typeof v === "boolean") {
      if (!v) return null;
      return [humanizeKey(k), "yes"];
    }
    if (k === "amendment_chain_rows") {
      const n = Number(v);
      if (!(n > 1)) return null;
      return [null, "Reported as " + n + " rows in the official file, folded into this one record"];
    }
    if (v == null || v === "" || (Array.isArray(v) && !v.length)) return null;
    let val;
    if (Array.isArray(v)) val = v.join(", ");
    else if (v && typeof v === "object") val = Object.entries(v).map(([a, b]) => a + ": " + b).join("; ");
    else { const m = moneyShow(k, v); val = m != null ? m : v; }
    return [humanizeKey(k), val];
  }
  function dateLine(d) {
    if (!d) return "—";
    const p = String(d).split("-");
    if (p.length < 3) return d;
    const mo = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][+p[1] - 1];
    return `${mo} ${+p[2]}, ${p[0]}`;
  }
  // bilingual "English|French" values the source publishes: show the English
  // side (the first non-empty part)
  function en(v) {
    if (v == null) return "";
    const s = String(v).trim();
    if (s.indexOf("|") === -1) return s;
    for (const p of s.split("|")) { const t = p.trim(); if (t) return t; }
    return s;
  }
  // official data-dictionary codes, translated with the code shown: "Academia (S)"
  const RECIP_TYPE = { A: "Indigenous recipients", F: "For-profit organizations", G: "Government", I: "International (non-government)", N: "Not-for-profit organizations and charities", O: "Other", P: "Individual or sole proprietorships", S: "Academia" };
  const AGREEMENT_TYPE = { C: "Contribution", CONTRIBUTION: "Contribution", G: "Grant", GRANT: "Grant", O: "Other transfer payment" };
  const AGREEMENT_CODE = { C: "C", CONTRIBUTION: "C", G: "G", GRANT: "G", O: "O" };
  const PROVINCE = { AB: "Alberta", BC: "British Columbia", MB: "Manitoba", NB: "New Brunswick", NL: "Newfoundland and Labrador", NS: "Nova Scotia", NT: "Northwest Territories", NU: "Nunavut", ON: "Ontario", PE: "Prince Edward Island", QC: "Quebec", SK: "Saskatchewan", YT: "Yukon" };
  const COUNTRY = { AD: "Andorra", AE: "United Arab Emirates", AF: "Afghanistan", AG: "Antigua and Barbuda", AI: "Anguilla", AL: "Albania", AM: "Armenia", AO: "Angola", AQ: "Antarctica", AR: "Argentina", AS: "American Samoa", AT: "Austria", AU: "Australia", AW: "Aruba", AX: "Åland Islands", AZ: "Azerbaijan", BA: "Bosnia and Herzegovina", BB: "Barbados", BD: "Bangladesh", BE: "Belgium", BF: "Burkina Faso", BG: "Bulgaria", BH: "Bahrain", BI: "Burundi", BJ: "Benin", BL: "Saint Barthélemy", BM: "Bermuda", BN: "Brunei", BO: "Bolivia", BQ: "Caribbean Netherlands", BR: "Brazil", BS: "Bahamas", BT: "Bhutan", BW: "Botswana", BY: "Belarus", BZ: "Belize", CA: "Canada", CC: "Cocos (Keeling) Islands", CD: "Democratic Republic of the Congo", CF: "Central African Republic", CG: "Republic of the Congo", CH: "Switzerland", CI: "Côte d'Ivoire", CK: "Cook Islands", CL: "Chile", CM: "Cameroon", CN: "China", CO: "Colombia", CR: "Costa Rica", CU: "Cuba", CV: "Cape Verde", CW: "Curaçao", CX: "Christmas Island", CY: "Cyprus", CZ: "Czechia", DE: "Germany", DJ: "Djibouti", DK: "Denmark", DM: "Dominica", DO: "Dominican Republic", DZ: "Algeria", EC: "Ecuador", EE: "Estonia", EG: "Egypt", EH: "Western Sahara", ER: "Eritrea", ES: "Spain", ET: "Ethiopia", FI: "Finland", FJ: "Fiji", FK: "Falkland Islands", FM: "Micronesia", FO: "Faroe Islands", FR: "France", GA: "Gabon", GB: "United Kingdom", GD: "Grenada", GE: "Georgia", GF: "French Guiana", GG: "Guernsey", GH: "Ghana", GI: "Gibraltar", GL: "Greenland", GM: "Gambia", GN: "Guinea", GP: "Guadeloupe", GQ: "Equatorial Guinea", GR: "Greece", GS: "South Georgia and the South Sandwich Islands", GT: "Guatemala", GU: "Guam", GW: "Guinea-Bissau", GY: "Guyana", HK: "Hong Kong", HM: "Heard Island and the McDonald Islands", HN: "Honduras", HR: "Croatia", HT: "Haiti", HU: "Hungary", ID: "Indonesia", IE: "Ireland", IL: "Israel", IM: "Isle of Man", IN: "India", IO: "British Indian Ocean Territory", IQ: "Iraq", IR: "Iran", IS: "Iceland", IT: "Italy", JE: "Jersey", JM: "Jamaica", JO: "Jordan", JP: "Japan", KE: "Kenya", KG: "Kyrgyzstan", KH: "Cambodia", KI: "Kiribati", KM: "Comoros", KN: "Saint Kitts and Nevis", KP: "North Korea", KR: "South Korea", KW: "Kuwait", KY: "Cayman Islands", KZ: "Kazakhstan", LA: "Laos", LB: "Lebanon", LC: "Saint Lucia", LI: "Liechtenstein", LK: "Sri Lanka", LR: "Liberia", LS: "Lesotho", LT: "Lithuania", LU: "Luxembourg", LV: "Latvia", LY: "Libya", MA: "Morocco", MC: "Monaco", MD: "Moldova", ME: "Montenegro", MF: "Saint Martin", MG: "Madagascar", MH: "Marshall Islands", MK: "North Macedonia", ML: "Mali", MM: "Myanmar", MN: "Mongolia", MO: "Macao", MP: "Northern Mariana Islands", MQ: "Martinique", MR: "Mauritania", MS: "Montserrat", MT: "Malta", MU: "Mauritius", MV: "Maldives", MW: "Malawi", MX: "Mexico", MY: "Malaysia", MZ: "Mozambique", NA: "Namibia", NC: "New Caledonia", NE: "Niger", NF: "Norfolk Island", NG: "Nigeria", NI: "Nicaragua", NL: "Netherlands", NO: "Norway", NP: "Nepal", NR: "Nauru", NU: "Niue", NZ: "New Zealand", OM: "Oman", PA: "Panama", PE: "Peru", PF: "French Polynesia", PG: "Papua New Guinea", PH: "Philippines", PK: "Pakistan", PL: "Poland", PM: "Saint Pierre and Miquelon", PN: "Pitcairn", PR: "Puerto Rico", PS: "Palestine", PT: "Portugal", PW: "Palau", PY: "Paraguay", QA: "Qatar", RE: "Réunion", RO: "Romania", RS: "Serbia", RU: "Russia", RW: "Rwanda", SA: "Saudi Arabia", SB: "Solomon Islands", SC: "Seychelles", SD: "Sudan", SE: "Sweden", SG: "Singapore", SH: "Saint Helena, Ascension and Tristan da Cunha", SI: "Slovenia", SJ: "Svalbard and Jan Mayen", SK: "Slovakia", SL: "Sierra Leone", SM: "San Marino", SN: "Senegal", SO: "Somalia", SR: "Suriname", SS: "South Sudan", ST: "São Tomé and Príncipe", SV: "El Salvador", SX: "Sint Maarten", SY: "Syria", SZ: "Eswatini", TC: "Turks and Caicos Islands", TD: "Chad", TF: "French Southern Territories", TG: "Togo", TH: "Thailand", TJ: "Tajikistan", TK: "Tokelau", TL: "Timor-Leste", TM: "Turkmenistan", TN: "Tunisia", TO: "Tonga", TR: "Türkiye", TT: "Trinidad and Tobago", TV: "Tuvalu", TW: "Taiwan", TZ: "Tanzania", UA: "Ukraine", UG: "Uganda", UM: "United States Minor Outlying Islands", US: "United States", UY: "Uruguay", UZ: "Uzbekistan", VA: "Vatican City", VC: "Saint Vincent and the Grenadines", VE: "Venezuela", VG: "British Virgin Islands", VI: "U.S. Virgin Islands", VN: "Vietnam", VU: "Vanuatu", WF: "Wallis and Futuna", WS: "Samoa", YE: "Yemen", YT: "Mayotte", ZA: "South Africa", ZM: "Zambia", ZW: "Zimbabwe" };
  const COUNTRY_NAMES = { CANADA: "CA", "UNITED STATES": "US", "U.S.": "US" };
  const FACT_LABEL = { FISCAL_YEAR: "Fiscal year", RECIPIENT_TYPE: "Recipient type", AGREEMENT_END: "Agreement end" };
  const DETAIL_LABEL = { "OWNER ORG TITLE": "Department" };
  function codeLabel(map, v, codeOf, names) {
    if (v == null || v === "") return "";
    const s = String(v).trim();
    const up = s.toUpperCase();
    if (map[up]) { const c = codeOf ? (codeOf[up] || up) : up; return map[up] + " (" + c + ")"; }
    if (names && names[up] && map[names[up]]) { const c = names[up]; return map[c] + " (" + c + ")"; }
    return s;
  }
  // Canadian fiscal year (April–March) from a date: 2026-07 -> "2026-27"
  function fiscalYear(d) {
    if (!d) return "—";
    const p = String(d).split("-");
    if (p.length < 2) return String(d).slice(0, 4);
    const y = +p[0], m = +p[1];
    return m >= 4 ? y + "-" + String(y + 1).slice(-2) : (y - 1) + "-" + String(y).slice(-2);
  }
  // a record's own date; if it falls after today, flag it as a likely source error
  function pubDate(d) {
    if (!d) return "—";
    const txt = dateLine(d);
    const p = String(d).split("-");
    if (p.length >= 3) {
      const dt = new Date(+p[0], +p[1] - 1, +p[2]);
      const today = new Date(); today.setHours(0, 0, 0, 0);
      if (dt > today) return txt + " — as published (likely source error)";
    }
    return txt;
  }
  function stampParts(d) {
    if (!d) return { day: "—", sub: "NO DATE" };
    const p = String(d).split("-");
    if (p.length < 3) return { day: String(d).slice(0, 4), sub: "YEAR ONLY" };
    const mo = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"][+p[1] - 1];
    return { day: String(+p[2]), sub: `${mo} ${p[0]}` };
  }
  function mentions(rec, role, type) {
    return (rec.mentions || []).filter((m) => (!role || m.role === role) && (!type || m.entity_type === type)).map((m) => m.entity_raw);
  }
  function first(rec, role, type) { return mentions(rec, role, type)[0] || ""; }
  function fetchLabel(rec) {
    if (rec.install_method === "prebuilt") {
      const d = rec.capture_date ? String(rec.capture_date).slice(0, 10) : "an unknown date";
      return "built from the official file on " + d +
        "; installed from release " + (rec.data_tag || "the bundled data release");
    }
    return {
      bulk_live: "fetched live from the official host",
      bulk_archived: "archived copy of the official file",
      on_demand: "fetched live from the official host",
      user_supplied: "file provided by the user",
    }[rec.fetch_method] || rec.fetch_method || "—";
  }
  function provRows(rec) {
    const rows = [];
    if (rec.source_url) rows.push(["SOURCE", rec.source_url]);
    if (rec.mirror_url) rows.push(["MIRROR", rec.mirror_url]);
    if (rec.snapshot_at) rows.push(["SNAPSHOT", String(rec.snapshot_at).slice(0, 16).replace("T", " ")]);
    if (rec.capture_date) rows.push(["CAPTURED", String(rec.capture_date).slice(0, 16).replace("T", " ")]);
    rows.push(["FETCH", fetchLabel(rec)]);
    rows.push(["LOCAL ID", String(rec.record_id || "")]);
    return rows;
  }

  /* ---------- layout builders ---------- */

  function layoutLobbyingMcr(r) {
    const e = r.extra || {};
    const client = first(r, "client_organization", "org") || "";
    const inst = first(r, "institution", "org") || "";
    const poh = mentions(r, "public_office_holder", "person");
    const reg = first(r, "registrant", "person") || "";
    return {
      type: "MONTHLY COMMUNICATION",
      title: client || r.title,
      subtitle: inst,
      dateLine: pubDate(r.record_date),
      ref: r.source_ref || "",
      stats: [
        ["COMMUNICATION", pubDate(r.record_date)],
        ["POSTED", e.posted_date ? dateLine(e.posted_date) : "—"],
        ["OFFICIALS", String(poh.length)],
      ],
      sections: [
        { label: "WHAT THE COMMUNICATION WAS ABOUT", tags: [], items: (e.subject_details || e.subject_codes || []).length ?
          [{ k: null, v: (e.subject_details || e.subject_codes).join(" • ") }] : [{ k: null, v: "—" }] },
        { label: "ORGANIZATION", tags: ["who"], items: [{ k: "CLIENT / ORGANIZATION", v: client || "—" }] },
        { label: "GOVERNMENT CONTACT", tags: ["who", "evidence"], items: [
          { k: "GOVERNMENT INSTITUTION(S)", v: inst || "—" },
          { k: "PUBLIC OFFICE HOLDER(S)", v: poh.length ? poh.join("; ") : "—" },
        ] },
        { label: "FILING CONTEXT", tags: ["who"], items: [
          { k: "REGISTRANT", v: reg || "—" },
          ...(e.registrant_number ? [[ "REGISTRANT NUMBER", e.registrant_number ]] : []),
        ] },
      ],
    };
  }

  function layoutTravel(r) {
    const e = r.extra || {};
    const trav = first(r, "traveller", "person") || "";
    const dept = first(r, "institution", "org") || "";
    let dur = "—";
    if (r.record_date && e.end_date) {
      const a = new Date(r.record_date), b = new Date(e.end_date);
      if (!isNaN(a) && !isNaN(b)) dur = Math.max(1, Math.round((b - a) / 864e5) + 1) + " DAYS";
    }
    return {
      type: "TRAVEL RECORD",
      title: trav || r.title,
      subtitle: dept,
      dateLine: r.record_date && e.end_date ? `${pubDate(r.record_date)} to ${dateLine(e.end_date)}` : pubDate(r.record_date),
      ref: r.source_ref || "",
      stats: [
        ["TOTAL TRIP", money(r.amount)],
        ["AIRFARE", money(e.airfare)],
        ["DURATION", dur],
      ],
      sections: [
        { label: "ITINERARY", tags: [], items: [{ k: "DESTINATION", v: e.destination || "—" }] },
        { label: "TRIP DETAILS", tags: ["who"], items: [
          { k: "DEPARTMENT", v: dept || "—" },
          { k: "PURPOSE", v: e.purpose || "—" },
        ] },
      ],
    };
  }

  function layoutGrants(r) {
    const e = r.extra || {};
    const recip = first(r, "recipient", "org") || "";
    const dept = en(e.owner_org_title);
    return {
      type: "GRANT / CONTRIBUTION",
      title: r.title || recip,
      subtitle: dept,
      dateLine: pubDate(r.record_date),
      ref: r.source_ref || "",
      stats: [
        ["AMOUNT", money(r.amount)],
        ["RECIPIENT TYPE", codeLabel(RECIP_TYPE, e.recipient_type) || "—"],
        ["FISCAL YEAR", fiscalYear(r.record_date)],
      ],
      sections: [
        { label: "PROGRAM / FUNDING", tags: [], items: [{ k: null, v: e.program || "—" }] },
        { label: "PUBLISHED DESCRIPTION", tags: [], items: [{ k: null, v: e.description || "—" }] },
        ...(e.expected_results ? [{ label: "EXPECTED RESULTS", tags: [], items: [{ k: null, v: e.expected_results }] }] : []),
        ...(e.additional_information ? [{ label: "ADDITIONAL INFORMATION", tags: [], items: [{ k: null, v: e.additional_information }] }] : []),
        { label: "RECIPIENT", tags: ["who", "money"], items: [
          { k: "ORGANIZATION", v: recip || "—" },
          ...(e.recipient_province ? [[ "PROVINCE / TERRITORY", codeLabel(PROVINCE, e.recipient_province) ]] : []),
          ...(e.recipient_city ? [[ "CITY", en(e.recipient_city) ]] : []),
          ...(e.recipient_country ? [[ "COUNTRY", codeLabel(COUNTRY, e.recipient_country, null, COUNTRY_NAMES) ]] : []),
          ...(e.federal_riding ? [[ "FEDERAL RIDING", e.federal_riding ]] : []),
        ] },
        { label: "AGREEMENT", tags: ["money"], items: [
          ["TYPE", codeLabel(AGREEMENT_TYPE, e.agreement_type, AGREEMENT_CODE) || "—"],
          ["AGREEMENT NUMBER", e.agreement_number || "—"],
          ["END DATE", e.agreement_end_date ? dateLine(e.agreement_end_date) : "—"],
        ] },
        ...(e.naics ? [{ label: "CLASSIFICATION", tags: ["evidence"], items: [["NAICS", e.naics]] }] : []),
      ],
    };
  }

  function layoutContracts(r) {
    const e = r.extra || {};
    const sup = first(r, "supplier", "org") || first(r, null, "org") || "";
    const dept = first(r, "department", "org") || first(r, "institution", "org") || "";
    return {
      type: "GOVERNMENT CONTRACT",
      title: sup || r.title,
      subtitle: dept,
      dateLine: e.contract_start ? pubDate(e.contract_start) : pubDate(r.record_date),
      ref: r.source_ref || "",
      stats: [
        ["CONTRACT VALUE", money(r.amount)],
        ["STATUS", e.status || "—"],
        ["INSTRUMENT", e.instrument_type || "—"],
      ],
      sections: [
        { label: "CONTRACT", tags: ["money"], items: [
          ["START", e.contract_start ? pubDate(e.contract_start) : "—"],
          ["END", e.contract_end ? dateLine(e.contract_end) : "—"],
          ["TOTAL VALUE (AS FILED)", moneyShow("total_contract_value", e.total_contract_value) || e.total_contract_value || "—"],
        ] },
        { label: "PROCUREMENT", tags: ["evidence"], items: [
          ["CATEGORY", e.procurement_category || "—"],
          ["DESCRIPTION", e.unspsc_description || "—"],
        ] },
        { label: "SUPPLIER", tags: ["who"], items: [
          { k: "ORGANIZATION", v: sup || "—" },
          ...(e.supplier_city ? [[ "CITY", e.supplier_city ]] : []),
          ...(e.supplier_province ? [[ "PROVINCE", e.supplier_province ]] : []),
        ] },
      ],
    };
  }

  function layoutGeneric(r) {
    const e = r.extra || {};
    const stats = [["RECORDED", pubDate(r.record_date)]];
    if (r.amount != null) stats.push(["AMOUNT", money(r.amount)]);
    stats.push(["SOURCE", r.source_id]);
    // when a narrative is attached, its PUBLISHED DETAILS section carries the
    // raw fields — the generic dump would duplicate them
    const items = r.narrative ? [] : Object.entries(e)
      .map(([k, v]) => extraItem(k, v))
      .filter((it) => it != null);
    const ents = (r.mentions || []).map((m) => `${m.entity_raw}  [${m.role || m.entity_type}]`);
    const L = {
      type: e.doc_type ? `${r.source_id} ${e.doc_type}`.toUpperCase() : r.source_id.toUpperCase(),
      title: r.title,
      subtitle: en(e.organization || e.owner_org_title),
      dateLine: pubDate(r.record_date),
      ref: r.source_ref || "",
      stats,
      sections: [
        ...(items.length ? [{ label: "DETAILS", tags: [], items }] : []),
        ...(ents.length ? [{ label: "ENTITIES", tags: ["who"], items: ents.map((v) => ({ k: null, v })) }] : []),
      ],
    };
    if (typeof e.content === "string" && e.content.length > 300 && !r.narrative) {
      L.fulltext = { label: "FULL TEXT", text: e.content };
    }
    return L;
  }

  function layoutRecord(r) {
    const f = {
      lobbying_mcr: layoutLobbyingMcr,
      travel: layoutTravel,
      grants: layoutGrants,
      contracts: layoutContracts,
    }[r.source_id];
    const L = (f || layoutGeneric)(r);
    if (r.narrative) {
      const n = r.narrative;
      L.narrative = { ...n, facts: (n.facts || []).map((f) => [FACT_LABEL[f[0]] || humanizeKey(f[0]), f[1]]) };
      if (n.details && n.details.length) {
        L.sections.push({
          label: "PUBLISHED DETAILS", tags: ["evidence"],
          items: n.details.map((d) => {
            const m = moneyShow(d[0], d[1]);
            return { k: DETAIL_LABEL[d[0]] || humanizeKey(d[0]), v: m != null ? m : d[1] };
          }),
        });
      }
      // the narrative block owns the verbatim paragraphs — drop raw copies
      const owned = new Set((n.sections || []).map((s) => String(s[1]).trim()));
      L.sections = L.sections
        .map((s) => ({ ...s, items: s.items.filter((it) => !owned.has(String(it.v || "").trim())) }))
        .filter((s) => s.items.length);
    }
    L.rec = r;
    L.sections = (L.sections || []).map((s) => ({
      label: s.label,
      tags: s.tags || [],
      items: s.items.map((it) => Array.isArray(it) ? { k: it[0], v: it[1] } : it),
    })).filter((s) => s.items.length);
    return L;
  }

  // one line per search result, in the sheet's own language: a mono meta line
  // (date, source, reference, provenance) with the amount at the right, then
  // the title, wrapped as many lines as it needs — no caps anywhere
  function layoutSearch(meta, rows) {
    const n = rows.length;
    const liveN = rows.filter((r) => r.live).length;
    const withAmt = rows.filter((r) => r.amount != null);
    const totalAmt = withAmt.length ? withAmt.reduce((s, r) => s + r.amount, 0) : null;
    const stats = [["RESULTS", n.toLocaleString()]];
    if (totalAmt != null) stats.push(["AMOUNT", money(totalAmt)]);
    stats.push(["SOURCES", String(new Set(rows.map((r) => r.source)).size)]);
    stats.push(["RUN", meta.runAt]);
    const sections = [];
    if (meta.filters.length) sections.push({ label: "FILTERS", tags: ["evidence"], items: meta.filters });
    return {
      type: "SEARCH REPORT",
      title: meta.title,
      subtitle: meta.subtitle || "",
      stampDate: meta.stampDate,
      ref: "",
      stats,
      sections,
      results: rows,
      resultsLabel: n === meta.total ? "RESULTS (" + n.toLocaleString() + ")" :
        "RESULTS (" + n.toLocaleString() + " OF " + meta.total.toLocaleString() + " — THE REST ARE NOT SHOWN)",
      prov: {
        head: "OFFICIAL PROVENANCE — DATA RELEASE",
        stamp: "SEARCH REPORT",
        rows: meta.prov,
      },
      searchMeta: meta,
      rec: null,
    };
  }

  /* ---------- canvas primitives ---------- */

  let _mctx = null;
  function measure() {
    if (!_mctx) _mctx = document.createElement("canvas").getContext("2d");
    return _mctx;
  }

  function wrap(ctx, text, maxW, maxLines) {
    const words = String(text == null ? "" : text).split(/\s+/);
    const lines = [];
    let cur = "", overflow = false;
    for (const w of words) {
      const t = cur ? cur + " " + w : w;
      if (ctx.measureText(t).width <= maxW) cur = t;
      else {
        if (cur) lines.push(cur);
        else overflow = true;
        cur = w;
        if (lines.length === maxLines - 1) { overflow = true; break; }
      }
    }
    if (cur) {
      if (lines.length < maxLines) lines.push(cur);
      else overflow = true;
    }
    if (overflow && lines.length === maxLines) {
      let last = lines[maxLines - 1];
      while (ctx.measureText(last + "…").width > maxW && last.length) last = last.slice(0, -1);
      lines[maxLines - 1] = last + "…";
    }
    return lines;
  }

  function drawSpaced(ctx, text, x, y, sp) {
    for (const ch of text) { ctx.fillText(ch, x, y); x += ctx.measureText(ch).width + sp; }
  }

  function rrect(ctx, x, y, w, h, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + w, y, x + w, y + h, r);
    ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + w, y, r);
    ctx.closePath();
  }

  /* ---------- mode ---------- */

  function focusTag(mode) {
    return { balanced: null, who: "who", money: "money", evidence: "evidence" }[mode] || null;
  }

  function orderedSections(L, mode) {
    const s = L.sections.slice();
    const tag = focusTag(mode);
    if (!tag) return s;
    s.sort((a, b) => (b.tags.includes(tag) ? 1 : 0) - (a.tags.includes(tag) ? 1 : 0));
    return s;
  }

  function isFocus(sec, mode) {
    const tag = focusTag(mode);
    return !!tag && sec.tags.includes(tag);
  }

  /* ---------- heights (must mirror the draw exactly) ---------- */

  // the date stamp's reference line wraps instead of cutting, so the stamp
  // grows with it
  function stampRefLines(L) {
    if (!L.ref) return 0;
    const ctx = measure();
    ctx.font = `600 8.5px ${MONO}`;
    return wrap(ctx, "REF " + L.ref, 88, Infinity).length;
  }

  function stampH(L) {
    const rl = stampRefLines(L);
    return rl ? 80 + (rl - 1) * 11 : 64;
  }

  function headerH(L) {
    const ctx = measure();
    ctx.font = `700 26px ${FONT}`;
    const tl = wrap(ctx, L.title, W - M * 2 - 190, Infinity).length;
    ctx.font = `400 13px ${FONT}`;
    const sl = L.subtitle ? wrap(ctx, L.subtitle, W - M * 2 - 190, Infinity).length : 0;
    const titleBottom = 90 + (tl - 1) * 35 + 13 + (sl ? 14 + (sl - 1) * 16 + 13 : 0);
    return Math.max(titleBottom, 2 + stampH(L)) + 24;
  }

  const STRIP_H = 64;

  const LABEL_COL = 154; // label column inside a labelled item (x+12 .. x+166)

  // the wrapped lines of an item's label and value — no line caps anywhere,
  // the row is as tall as its content
  function itemLines(ctx, it, colW) {
    if (it.k) {
      ctx.font = `600 10.5px ${FONT}`;
      const ll = wrap(ctx, String(it.k), LABEL_COL - 12, Infinity);
      ctx.font = `500 13px ${FONT}`;
      const vl = wrap(ctx, it.v, colW - 178, Infinity);
      return { ll, vl, lines: Math.max(ll.length, vl.length) };
    }
    ctx.font = `500 13px ${FONT}`;
    const vl = wrap(ctx, it.v, colW - 24, Infinity);
    return { ll: [], vl, lines: vl.length };
  }

  function itemH(ctx, it, colW) {
    return itemLines(ctx, it, colW).lines * 18 + 15;
  }

  function sectionH(sec, mode, colW) {
    const ctx = measure();
    let h = 30; // tick + label block
    for (const it of sec.items) {
      h += itemH(ctx, it, colW);
    }
    return h + 8;
  }

  function packColumns(sections, mode, colW) {
    const colH = [0, 0];
    for (const sec of sections) {
      const sh = sectionH(sec, mode, colW);
      const c = colH[0] <= colH[1] ? 0 : 1;
      colH[c] += sh + 18;
    }
    return Math.max(colH[0], colH[1]);
  }

  function fulltextH(L) {
    if (!L.fulltext) return 0;
    const ctx = measure();
    ctx.font = `400 11.5px ${FONT}`;
    const n = wrap(ctx, L.fulltext.text, W - M * 2 - 24, Infinity).length;
    return 34 + n * 17 + 12;
  }

  // the meta line of one result row: date, source, reference, provenance —
  // mono, small; the title below it is the record's own text, never capped
  function resultMeta(r) {
    return dateLine(r.date) + "  ·  " + String(r.source).toUpperCase() +
      (r.ref ? "  ·  REF " + r.ref : "") + "  ·  " + (r.live ? "LIVE PORTAL" : "LOCAL DATA");
  }

  // meta block (m lines @13) + 12 gap + title block (t lines @17) + 20 pad
  function resultRowH(ctx, r) {
    ctx.font = `600 9.5px ${MONO}`;
    const m = wrap(ctx, resultMeta(r), W - M * 2 - 150, Infinity).length;
    ctx.font = `500 12.5px ${FONT}`;
    const t = wrap(ctx, r.title || "(untitled)", W - M * 2 - 24, Infinity).length;
    return m * 13 + 12 + t * 17 + 20;
  }

  function resultsH(L) {
    if (!L.results) return 0;
    const ctx = measure();
    let h = 30; // tick + label block
    for (const r of L.results) h += resultRowH(ctx, r);
    return h + 8;
  }

  // one pass, cached on the layout — heights and drawing must mirror exactly
  function narrBlocks(L) {
    if (L.narrCache) return L.narrCache;
    const n = L.narrative;
    if (!n) return null;
    const ctx = measure();
    const w0 = W - M * 2 - 26;
    const b = { lead: [], factRows: [], secs: [] };
    ctx.font = `500 14px ${FONT}`;
    b.lead = wrap(ctx, n.lead || "", w0, Infinity);
    ctx.font = `600 10.5px ${FONT}`;
    let row = [], used = 0;
    for (const [k, v] of n.facts || []) {
      const tw = ctx.measureText(String(k) + " ").width + ctx.measureText(String(v)).width + 28;
      if (used + tw > w0 && row.length) { b.factRows.push(row); row = []; used = 0; }
      row.push([k, v]); used += tw;
    }
    if (row.length) b.factRows.push(row);
    ctx.font = `400 11.5px ${FONT}`;
    for (const [heading, text] of n.sections || []) {
      const paras = String(text).split(/\n{2,}/).map((p) => p.replace(/\s*\n\s*/g, " ").trim()).filter(Boolean);
      const lines = [];
      for (const p of paras) lines.push(...wrap(ctx, p, w0, Infinity));
      if (lines.length) b.secs.push({ heading, lines });
    }
    L.narrCache = b;
    return b;
  }

  function narrH(L) {
    const b = narrBlocks(L);
    if (!b) return 0;
    let h = 36; // tick + label
    h += b.lead.length * 19 + 8;
    h += b.factRows.length * 24;
    for (const s of b.secs) h += 18 + s.lines.length * 17;
    return h + 8;
  }

  function provRowLines(ctx, rows, w) {
    return rows.map((r) => wrap(ctx, r[1], w - 120 - 150, Infinity).length);
  }

  function provRowsFor(L) {
    return L.prov ? L.prov.rows : provRows(L.rec);
  }

  function provH(L, mode) {
    const rows = provRowsFor(L);
    const ctx = measure();
    const lineH = mode === "evidence" ? 20 : 19;
    ctx.font = `${mode === "evidence" ? 12.5 : 11.5}px ${MONO}`;
    let h = 48;
    for (const n of provRowLines(ctx, rows, W - M * 2)) h += n * lineH;
    return h + 16;
  }

  function totalH(L, mode) {
    const colW = (W - M * 2 - 20) / 2;
    const evFirst = mode === "evidence";
    let h = M + headerH(L) + 18 + STRIP_H;
    if (L.narrative) h += 22 + narrH(L);
    if (evFirst) h += 22 + provH(L, mode) + 22;
    h += 22 + packColumns(orderedSections(L, mode), mode, colW);
    if (L.results) h += 22 + resultsH(L);
    if (L.fulltext) h += 22 + fulltextH(L);
    if (!evFirst) h += 22 + provH(L, mode);
    h += 16 + 34; // footer
    return h;
  }

  /* ---------- draw ---------- */

  function drawMasthead(ctx, L, y0) {
    const w0 = W - M * 2;
    // kicker
    ctx.fillStyle = RED;
    ctx.font = `700 11px ${FONT}`;
    drawSpaced(ctx, L.results ? "CANOPENER SEARCH REPORT" : "GOVERNMENT OF CANADA RECORD", M, y0 + 14, 2.2);
    ctx.fillRect(M, y0 + 22, 150, 2);
    // date stamp (right) — grows when the reference wraps
    const sx = M + w0 - 104, sy = y0 + 2, sh = stampH(L);
    const sp = stampParts(L.stampDate || (L.rec ? L.rec.record_date : null));
    ctx.fillStyle = PAPER2;
    rrect(ctx, sx, sy, 104, sh, 6);
    ctx.fill();
    ctx.strokeStyle = "rgba(200,52,31,.55)";
    ctx.lineWidth = 1.5;
    ctx.setLineDash([5, 4]);
    rrect(ctx, sx, sy, 104, sh, 6);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = INK;
    ctx.font = `800 30px ${FONT}`;
    ctx.textAlign = "center";
    ctx.fillText(sp.day, sx + 52, sy + 40);
    ctx.fillStyle = DIMT;
    ctx.font = `600 10px ${FONT}`;
    ctx.fillText(sp.sub, sx + 52, sy + 58);
    if (L.ref) {
      ctx.fillStyle = INK2;
      ctx.font = `600 8.5px ${MONO}`;
      wrap(ctx, "REF " + L.ref, 88, Infinity).forEach((t, i) => ctx.fillText(t, sx + 52, sy + 72 + i * 11));
    }
    ctx.textAlign = "left";
    // type
    ctx.fillStyle = INK;
    ctx.font = `800 19px ${FONT}`;
    drawSpaced(ctx, L.type, M, y0 + 56, 1.6);
    // title — the full text, wrapping as many lines as it needs
    ctx.font = `700 26px ${FONT}`;
    const tl = wrap(ctx, L.title, w0 - 190, Infinity);
    tl.forEach((t, i) => ctx.fillText(t, M, y0 + 90 + i * 35));
    if (L.subtitle) {
      ctx.fillStyle = INK2;
      ctx.font = `400 13px ${FONT}`;
      wrap(ctx, L.subtitle, w0 - 190, Infinity).forEach((t, i) =>
        ctx.fillText(t, M, y0 + 90 + tl.length * 35 + 14 + i * 16));
    }
    // bottom hairline + red tick
    const hy = y0 + headerH(L);
    ctx.fillStyle = LINE;
    ctx.fillRect(M, hy, w0, 1.5);
    ctx.fillStyle = RED;
    ctx.fillRect(M, hy - 1, 58, 3.5);
  }

  function isMoneyStat(label) {
    return /AMOUNT|VALUE|TRIP/.test(label);
  }

  function drawStrip(ctx, L, y, mode) {
    const w0 = W - M * 2;
    const n = L.stats.length;
    ctx.fillStyle = PAPER2;
    rrect(ctx, M, y, w0, STRIP_H, 8);
    ctx.fill();
    const bw = w0 / n;
    L.stats.forEach((s, i) => {
      const x = M + i * bw;
      if (i > 0) {
        ctx.fillStyle = LINE;
        ctx.fillRect(x, y + 12, 1, STRIP_H - 24);
      }
      const money = isMoneyStat(s[0]);
      ctx.fillStyle = DIMT;
      ctx.font = `600 10px ${FONT}`;
      drawSpaced(ctx, s[0], x + 16, y + 25, 0.8);
      ctx.fillStyle = money ? RED : INK;
      ctx.font = `700 ${(mode === "money" && money ? 20 : money ? 16.5 : 15.5)}px ${FONT}`;
      ctx.fillText(String(s[1]), x + 16, y + 50);
    });
  }

  function drawSection(ctx, sec, x, top, colW, mode) {
    const focus = isFocus(sec, mode);
    const y = top + 12; // label baseline
    ctx.font = `700 12px ${FONT}`;
    const lw = ctx.measureText(sec.label).width + sec.label.length; // +letter spacing approx
    if (focus) {
      ctx.fillStyle = "rgba(200,52,31,.13)";
      rrect(ctx, x - 10, y - 14, lw + 30, 21, 4);
      ctx.fill();
    }
    ctx.fillStyle = RED;
    ctx.fillRect(x, y - 11, 4, 15);
    ctx.fillStyle = INK;
    ctx.font = `700 12px ${FONT}`;
    drawSpaced(ctx, sec.label, x + 11, y, 1);
    let ty = y + 6; // item tops: baselines at ty + 12
    for (const it of sec.items) {
      const { ll, vl, lines } = itemLines(ctx, it, colW);
      if (ll.length) {
        ctx.fillStyle = DIMT;
        ctx.font = `600 10.5px ${FONT}`;
        ll.forEach((t, i) => drawSpaced(ctx, t, x + 12, ty + 12 + i * 18, 0.5));
      }
      ctx.fillStyle = INK;
      ctx.font = `500 13px ${FONT}`;
      vl.forEach((t, i) => ctx.fillText(t, it.k ? x + 166 : x + 12, ty + 12 + i * 18));
      const sep = ty + 12 + (lines - 1) * 18 + 9;
      ctx.fillStyle = LINE;
      ctx.fillRect(x + 12, sep, colW - 24, 1);
      ty = sep + 12;
    }
    return top + sectionH(sec, mode, colW);
  }

  function drawBody(ctx, L, top, mode) {
    const colW = (W - M * 2 - 20) / 2;
    const secs = orderedSections(L, mode);
    const tag = focusTag(mode);
    const curs = [top, top];
    for (const sec of secs) {
      const sh = sectionH(sec, mode, colW);
      const c = curs[0] <= curs[1] ? 0 : 1;
      const x = M + c * (colW + 20);
      ctx.save();
      if (tag && !isFocus(sec, mode)) ctx.globalAlpha = 0.55;
      drawSection(ctx, sec, x, curs[c], colW, mode);
      ctx.restore();
      curs[c] += sh + 18;
    }
    return Math.max(curs[0], curs[1]);
  }

  function drawFulltext(ctx, L, top) {
    const w0 = W - M * 2;
    ctx.fillStyle = RED;
    ctx.fillRect(M, top + 1, 4, 15);
    ctx.fillStyle = INK;
    ctx.font = `700 12px ${FONT}`;
    drawSpaced(ctx, L.fulltext.label, M + 11, top + 12, 1);
    ctx.font = `400 11.5px ${FONT}`;
    ctx.fillStyle = INK2;
    wrap(ctx, L.fulltext.text, w0 - 24, Infinity).forEach((t, i) =>
      ctx.fillText(t, M + 12, top + 34 + i * 17));
    return top + fulltextH(L);
  }

  function drawNarrative(ctx, L, top) {
    const b = narrBlocks(L);
    if (!b) return top;
    const w0 = W - M * 2;
    ctx.fillStyle = RED;
    ctx.fillRect(M, top + 1, 4, 15);
    ctx.fillStyle = INK;
    ctx.font = `700 12px ${FONT}`;
    drawSpaced(ctx, "IN PLAIN WORDS", M + 11, top + 12, 1);
    let y = top + 36;
    ctx.font = `500 14px ${FONT}`;
    ctx.fillStyle = INK;
    b.lead.forEach((t) => { ctx.fillText(t, M + 12, y); y += 19; });
    y += 8;
    for (const row of b.factRows) {
      let fx = M + 12;
      for (const [k, v] of row) {
        const kw = ctx.measureText(String(k) + " ").width;
        ctx.fillStyle = DIMT;
        ctx.font = `600 10.5px ${FONT}`;
        drawSpaced(ctx, String(k), fx, y, 0.5);
        ctx.fillStyle = INK2;
        ctx.font = `500 11.5px ${FONT}`;
        ctx.fillText(String(v), fx + kw, y);
        fx += kw + ctx.measureText(String(v)).width + 28;
      }
      y += 24;
    }
    for (const s of b.secs) {
      y += 18;
      ctx.fillStyle = DIMT;
      ctx.font = `700 11px ${FONT}`;
      drawSpaced(ctx, s.heading, M + 12, y, 1);
      y += 17;
      ctx.fillStyle = INK2;
      ctx.font = `400 11.5px ${FONT}`;
      s.lines.forEach((t) => { ctx.fillText(t, M + 12, y); y += 17; });
    }
    return top + narrH(L);
  }

  function drawProv(ctx, L, top, w, mode) {
    const x = M;
    const h = provH(L, mode);
    const rows = provRowsFor(L);
    const lineH = mode === "evidence" ? 20 : 19;
    ctx.fillStyle = PAPER2;
    rrect(ctx, x, top, w, h, 8);
    ctx.fill();
    ctx.strokeStyle = "rgba(200,52,31,.7)";
    ctx.lineWidth = 2;
    ctx.setLineDash([6, 5]);
    rrect(ctx, x, top, w, h, 8);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = RED;
    ctx.font = `700 10px ${FONT}`;
    drawSpaced(ctx, L.prov ? L.prov.head : "OFFICIAL PROVENANCE — LOCAL COPY", x + 16, top + 26, 1.2);
    ctx.font = `${mode === "evidence" ? 12.5 : 11.5}px ${MONO}`;
    let ry = top + 48;
    for (const r of rows) {
      ctx.fillStyle = DIMT;
      ctx.fillText(r[0], x + 16, ry);
      ctx.fillStyle = INK2;
      const valLines = wrap(ctx, r[1], w - 120 - 150, Infinity);
      valLines.forEach((t, i) => ctx.fillText(t, x + 96, ry + i * lineH));
      ry += valLines.length * lineH;
    }
    // LOCAL COPY stamp mark
    const sw = 122, sh = 32;
    const mx = x + w - 16 - sw, my = top + (h - sh) / 2;
    ctx.save();
    ctx.fillStyle = RED;
    rrect(ctx, mx, my, sw, sh, 4);
    ctx.fill();
    ctx.fillStyle = "#fff";
    ctx.font = `800 9.5px ${FONT}`;
    const label = L.prov ? L.prov.stamp : "LOCAL COPY";
    const tw = ctx.measureText(label).width + label.length * 1.5;
    drawSpaced(ctx, label, mx + (sw - tw) / 2, my + 20, 1.5);
    ctx.restore();
    return top + h;
  }

  function drawResults(ctx, L, top) {
    const w0 = W - M * 2;
    const y = top + 12; // label baseline
    ctx.fillStyle = RED;
    ctx.fillRect(M, y - 11, 4, 15);
    ctx.fillStyle = INK;
    ctx.font = `700 12px ${FONT}`;
    drawSpaced(ctx, L.resultsLabel, M + 11, y, 1);
    let ry = top + 20;
    for (const r of L.results) {
      const rh = resultRowH(ctx, r);
      const m = wrap(ctx, resultMeta(r), w0 - 150, Infinity, Infinity);
      ctx.font = `600 9.5px ${MONO}`;
      ctx.fillStyle = DIMT;
      m.forEach((t, i) => ctx.fillText(t, M + 12, ry + 10 + i * 13));
      if (r.amount != null) {
        ctx.fillStyle = RED;
        ctx.font = `700 12.5px ${FONT}`;
        ctx.textAlign = "right";
        ctx.fillText(money(r.amount), M + w0 - 12, ry + 10);
        ctx.textAlign = "left";
      }
      ctx.font = `500 12.5px ${FONT}`;
      ctx.fillStyle = INK;
      const tf = ry + 10 + m.length * 13 + 12;
      wrap(ctx, r.title || "(untitled)", w0 - 24, Infinity).forEach((t, i) =>
        ctx.fillText(t, M + 12, tf + i * 17));
      ctx.fillStyle = LINE;
      ctx.fillRect(M + 12, ry + rh - 10, w0 - 24, 1);
      ry += rh;
    }
    return top + resultsH(L);
  }

  function drawFooter(ctx, L, y) {
    const w0 = W - M * 2;
    ctx.fillStyle = LINE;
    ctx.fillRect(M, y, w0, 1);
    ctx.fillStyle = DIMT;
    ctx.font = `400 10px ${FONT}`;
    ctx.fillText("CANOPENER — local, yours, searchable", M, y + 22);
    const now = new Date();
    const mo = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][now.getMonth()];
    const stamp = `printed ${now.getDate()} ${mo} ${now.getFullYear()}`;
    ctx.textAlign = "right";
    ctx.fillText(stamp, M + w0, y + 22);
    ctx.textAlign = "left";
  }

  function drawShapes(ctx) {
    for (const s of st.shapes) {
      ctx.strokeStyle = s.color;
      ctx.lineWidth = 3;
      ctx.lineCap = "round";
      if (s.t === "rect") ctx.strokeRect(s.x, s.y, s.w, s.h);
      else {
        ctx.beginPath();
        ctx.ellipse(s.x + s.w / 2, s.y + s.h / 2, Math.max(2, Math.abs(s.w) / 2), Math.max(2, Math.abs(s.h) / 2), 0, 0, Math.PI * 2);
        ctx.stroke();
      }
    }
    if (st.drawing) {
      const d = st.drawing;
      ctx.strokeStyle = st.color;
      ctx.lineWidth = 3;
      if (d.t === "rect") ctx.strokeRect(d.x, d.y, d.w, d.h);
      else {
        ctx.beginPath();
        ctx.ellipse(d.x + d.w / 2, d.y + d.h / 2, Math.max(2, Math.abs(d.w) / 2), Math.max(2, Math.abs(d.h) / 2), 0, 0, Math.PI * 2);
        ctx.stroke();
      }
    }
  }

  function drawReport(ctx, L, mode) {
    const H = totalH(L, mode);
    ctx.fillStyle = PAPER;
    ctx.fillRect(0, 0, W, H);
    const w0 = W - M * 2;
    let y = M;
    drawMasthead(ctx, L, y);
    y += headerH(L) + 18;
    drawStrip(ctx, L, y, mode);
    y += STRIP_H + 22;
    if (L.narrative) y = drawNarrative(ctx, L, y) + 22;
    if (mode === "evidence") y = drawProv(ctx, L, y, w0, mode) + 22;
    y = drawBody(ctx, L, y, mode) + 22;
    if (L.results) y = drawResults(ctx, L, y) + 22;
    if (L.fulltext) y = drawFulltext(ctx, L, y) + 22;
    if (mode !== "evidence") y = drawProv(ctx, L, y, w0, mode);
    drawFooter(ctx, L, y + 16);
  }

  function render() {
    const cv = $("report-canvas");
    if (!st) return;
    const H = totalH(st.layout, st.mode);
    const pw = Math.round(W * st.zoom);
    const ph = Math.round(H * st.zoom);
    if (!cacheValid || !cacheCv || cacheCv.width !== pw || cacheCv.height !== ph) {
      // re-rasterize the sheet only when layout, mode or zoom (or the flag
      // image) changed — every other render is a blit + the shape layer
      if (!cacheCv) cacheCv = document.createElement("canvas");
      if (cacheCv.width !== pw) cacheCv.width = pw;
      if (cacheCv.height !== ph) cacheCv.height = ph;
      const cctx = cacheCv.getContext("2d");
      cctx.save();
      cctx.scale(st.zoom, st.zoom);
      drawReport(cctx, st.layout, st.mode);
      cctx.restore();
      cacheValid = true;
    }
    if (cv.width !== pw || cv.height !== ph) {
      // assigning width clears the canvas — only do it when the size actually
      // changed, not on every mousemove
      cv.width = pw;
      cv.height = ph;
      cv.style.width = pw + "px";
      cv.style.height = ph + "px";
    }
    const ctx = cv.getContext("2d");
    ctx.drawImage(cacheCv, 0, 0);
    ctx.save();
    ctx.scale(st.zoom, st.zoom);
    drawShapes(ctx);
    ctx.restore();
    $("zoom-pct").textContent = Math.round(st.zoom * 100) + "%";
  }

  function invalidReportCache() { cacheValid = false; }

  function scheduleRender() {
    if (rafPending) return;
    rafPending = true;
    requestAnimationFrame(() => { rafPending = false; render(); });
  }

  /* ---------- modal ---------- */

  function open(rec) {
    st = {
      rec,
      layout: layoutRecord(rec),
      mode: "balanced",
      zoom: 0.8,
      color: "#ffd400",
      shapes: [],
      drawing: null,
    };
    cacheValid = false;
    $("reportmodal").classList.remove("hidden");
    document.querySelectorAll("#reportmodal [data-mode]").forEach((b) => b.classList.toggle("on", b.dataset.mode === st.mode));
    render();
  }

  function openSearch(meta, rows) {
    st = {
      rec: null,
      layout: layoutSearch(meta, rows),
      mode: "balanced",
      zoom: 0.8,
      color: "#ffd400",
      shapes: [],
      drawing: null,
    };
    cacheValid = false;
    $("reportmodal").classList.remove("hidden");
    document.querySelectorAll("#reportmodal [data-mode]").forEach((b) => b.classList.toggle("on", b.dataset.mode === st.mode));
    render();
  }

  function close() { $("reportmodal").classList.add("hidden"); st = null; }

  function retheme() {
    if (!st) return;
    if (st.layout.results) openSearch(st.layout.searchMeta, st.layout.results);
    else open(st.rec);
  }

  function copyText() {
    const L = st.layout, r = st.rec;
    if (L.results) {
      const m = L.searchMeta;
      const lines = [
        "CANOPENER SEARCH REPORT",
        L.type,
        L.title,
      ];
      if (L.subtitle) lines.push(L.subtitle);
      lines.push("");
      L.stats.forEach((s) => lines.push(`${s[0]}: ${s[1]}`));
      for (const sec of L.sections) {
        lines.push("");
        lines.push(sec.label);
        for (const it of sec.items) lines.push(it.k ? `${it.k}: ${it.v}` : "• " + it.v);
      }
      lines.push("");
      lines.push(L.resultsLabel);
      L.results.forEach((res, i) => {
        lines.push(`${i + 1}. ${resultMeta(res)}${res.amount != null ? "  " + money(res.amount) : ""}`);
        lines.push("   " + (res.title || "(untitled)"));
      });
      lines.push("");
      lines.push(L.prov.head);
      L.prov.rows.forEach((p) => lines.push(`${p[0]}: ${p[1]}`));
      lines.push("CanOpener — local, yours, searchable");
      return lines.join("\n");
    }
    const lines = [
      "GOVERNMENT OF CANADA RECORD",
      L.type,
      L.title,
    ];
    if (L.subtitle) lines.push(L.subtitle);
    lines.push(`${L.dateLine}   REF ${L.ref || "—"}`);
    lines.push("");
    L.stats.forEach((s) => lines.push(`${s[0]}: ${s[1]}`));
    if (L.narrative) {
      const n = L.narrative;
      lines.push("");
      lines.push("IN PLAIN WORDS");
      if (n.lead) lines.push(n.lead);
      (n.facts || []).forEach(([k, v]) => lines.push(`${k}: ${v}`));
      for (const [h, t] of (n.sections || [])) {
        lines.push("");
        lines.push(h);
        lines.push(t);
      }
    }
    for (const sec of L.sections) {
      lines.push("");
      lines.push(sec.label);
      for (const it of sec.items) lines.push(it.k ? `${it.k}: ${it.v}` : "• " + it.v);
    }
    if (L.fulltext) {
      lines.push("");
      lines.push(L.fulltext.label);
      lines.push(L.fulltext.text); // the whole text — no truncation
    }
    lines.push("");
    lines.push("OFFICIAL PROVENANCE — LOCAL COPY");
    provRows(r).forEach((p) => lines.push(`${p[0]}: ${p[1]}`));
    lines.push("CanOpener — local, yours, searchable");
    return lines.join("\n");
  }

  function safeRef() {
    if (st.layout.results) {
      const s = String(st.layout.title).replace(/[^a-zA-Z0-9_-]/g, "").slice(0, 40);
      return "search-" + (s || "report");
    }
    const r = st.rec;
    const s = String(r.source_ref || r.record_id || "record").replace(/[^a-zA-Z0-9_-]/g, "").slice(0, 40);
    return s || "record";
  }

  async function sheetCanvas(scale) {
    if (document.fonts && document.fonts.ready) await document.fonts.ready;
    const H = totalH(st.layout, st.mode);
    const out = document.createElement("canvas");
    out.width = Math.round(W * scale);
    out.height = Math.round(H * scale);
    const ctx = out.getContext("2d");
    ctx.save();
    ctx.scale(scale, scale);
    drawReport(ctx, st.layout, st.mode);
    drawShapes(ctx);
    ctx.restore();
    return out;
  }

  function sheetDataUrl(scale) {
    return sheetCanvas(scale).then((cv) => cv.toDataURL("image/png"));
  }

  function sheetBlob(scale) {
    return sheetCanvas(scale).then((cv) => new Promise((res) => cv.toBlob(res, "image/png")));
  }

  async function sheetToVisible(scale) {
    if (document.fonts && document.fonts.ready) await document.fonts.ready;
    const cv = $("report-canvas");
    const H = totalH(st.layout, st.mode);
    cv.width = Math.round(W * scale);
    cv.height = Math.round(H * scale);
    cv.style.width = cv.width + "px";
    cv.style.height = cv.height + "px";
    const ctx = cv.getContext("2d");
    ctx.save();
    ctx.scale(scale, scale);
    drawReport(ctx, st.layout, st.mode);
    drawShapes(ctx);
    ctx.restore();
  }

  function browserDownload(dataUrl, name) {
    const a = document.createElement("a");
    a.download = name;
    a.href = dataUrl;
    a.click();
  }

  function nativeApi() {
    if (!window.pywebview) return Promise.resolve(null);
    if (window.pywebview.api) return Promise.resolve(window.pywebview.api);
    return new Promise((resolve) => {
      const t = setTimeout(() => resolve(window.pywebview ? window.pywebview.api || null : null), 2000);
      window.addEventListener("pywebviewinitialization", () => {
        clearTimeout(t);
        resolve(window.pywebview ? window.pywebview.api || null : null);
      }, { once: true });
    });
  }

  function savedToast(path) {
    toast(
      "Saved to " + path,
      "ok",
      {
        timeout: 7000,
        action: {
          label: "Open folder",
          fn: () => nativeApi().then((api) => api && api.open_folder && api.open_folder(path)),
        },
      }
    );
  }

  function wire() {
    const cv = $("report-canvas");
    let start = null;
    cv.addEventListener("mousedown", (e) => {
      if (!st) return;
      start = { x: e.offsetX / st.zoom, y: e.offsetY / st.zoom };
      st.drawing = { t: $("hl-shape").dataset.shape, x: start.x, y: start.y, w: 0, h: 0 };
    });
    cv.addEventListener("mousemove", (e) => {
      if (!st || !st.drawing) return;
      st.drawing.w = e.offsetX / st.zoom - start.x;
      st.drawing.h = e.offsetY / st.zoom - start.y;
      scheduleRender();
    });
    const finish = () => {
      if (!st || !st.drawing) return;
      if (Math.abs(st.drawing.w) > 6 || Math.abs(st.drawing.h) > 6)
        st.shapes.push({ ...st.drawing, color: st.color });
      st.drawing = null;
      render();
    };
    cv.addEventListener("mouseup", finish);
    cv.addEventListener("mouseleave", finish);

    $("hl-shape").addEventListener("click", function () {
      this.dataset.shape = this.dataset.shape === "rect" ? "circle" : "rect";
      this.textContent = this.dataset.shape === "rect" ? "Rectangle" : "Circle";
    });
    $("hl-color").addEventListener("input", (e) => { st.color = e.target.value; });
    $("hl-undo").addEventListener("click", () => { if (st) { st.shapes.pop(); render(); } });
    $("hl-clear").addEventListener("click", () => { if (st) { st.shapes = []; render(); } });

    document.querySelectorAll("#reportmodal [data-mode]").forEach((b) =>
      b.addEventListener("click", () => {
        if (!st) return;
        st.mode = b.dataset.mode;
        document.querySelectorAll("#reportmodal [data-mode]").forEach((x) => x.classList.toggle("on", x === b));
        invalidReportCache();
        render();
      }));

    $("zoom-in").addEventListener("click", () => { if (st) { st.zoom = Math.min(3, st.zoom + 0.15); invalidReportCache(); render(); } });
    $("zoom-out").addEventListener("click", () => { if (st) { st.zoom = Math.max(0.3, st.zoom - 0.15); invalidReportCache(); render(); } });

    $("report-copyimg").addEventListener("click", async () => {
      if (!st) return;
      try {
        const blob = await sheetBlob(2);
        if (!blob) throw new Error("empty image");
        await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
        toast("Report image copied to the clipboard");
      } catch (e) {
        toast("Copy image was refused by the window — use Export PNG instead.");
      }
    });
    $("report-copytext").addEventListener("click", async () => {
      if (!st) return;
      try {
        await navigator.clipboard.writeText(copyText());
        toast("Report copied as text");
      } catch (e) {
        toast("Text copy blocked: " + e.message);
      }
    });
    $("report-print").addEventListener("click", async () => {
      if (!st) return;
      const old = { w: cv.width, h: cv.height, sw: cv.style.width, sh: cv.style.height };
      let restored = false;
      const restore = () => {
        if (restored) return;
        restored = true;
        cv.width = old.w;
        cv.height = old.h;
        cv.style.width = old.sw;
        cv.style.height = old.sh;
        if (st) render();
      };
      window.addEventListener("afterprint", restore, { once: true });
      const safety = setTimeout(restore, 8000);
      try {
        await sheetToVisible(2);
        window.print();
      } catch (e) {
        clearTimeout(safety);
        restore();
        toast("Print failed: " + e.message);
      }
    });
    $("report-export").addEventListener("click", async () => {
      if (!st) return;
      const name = `canopener-report-${safeRef()}.png`;
      let dataUrl = null;
      try {
        dataUrl = await sheetDataUrl(2);
        const api = await nativeApi();
        if (api && api.save_png) {
          const res = await api.save_png(dataUrl, name);
          if (res === null) return;
          if (res && res.error) throw new Error(res.error);
          if (res && res.path) {
            savedToast(res.path);
            return;
          }
        }
        browserDownload(dataUrl, name);
        toast("Export started");
      } catch (e) {
        if (!dataUrl) {
          toast("Export failed: " + e.message);
          return;
        }
        browserDownload(dataUrl, name);
        toast("Export started (browser download)");
      }
    });
    $("report-close").addEventListener("click", close);
    $("report-close2").addEventListener("click", close);
  }

  // toast is defined in app.js; fall back quietly
  function toast(msg, level, opts) {
    if (window.toast) window.toast(msg, level, opts);
    else console.log(msg);
  }

  document.addEventListener("DOMContentLoaded", () => { wire(); });
  window.Report = { open, close, retheme, openSearch };
})();
