#!/usr/bin/env python3
"""
build_data.py - turns the "Automated-Funding-Database" Google Sheet into the
single summary file the dashboard reads (data/dashboard.json).

Analogy: think of this script as a records clerk. Every refresh it walks to the
filing cabinet (the Google Sheet), photocopies ONLY the folders the dashboard
needs (never the ROLES tab with passcodes), adds up the figures, and files one
tidy summary sheet for the executive.

How it reads the sheet (it tries these in order):
  1. Service account  - if the secret GCP_SA_KEY is set (works even when the
                        sheet is restricted, the most secure option).
  2. Shared-link CSV  - if the sheet is shared as "Anyone with the link can view".
  3. Local folder     - for testing: --from-dir path/with/TAB_NAME.csv files.

Usage:
  SHEET_ID=xxxx python scripts/build_data.py --out data/dashboard.json
  python scripts/build_data.py --from-dir ./csv --out data/dashboard.json
"""
import argparse
import csv
import datetime as dt
import io
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(ROOT, "dashboard.config.json"), encoding="utf-8") as fh:
    CONFIG = json.load(fh)

TZ = ZoneInfo(CONFIG.get("timezone", "Asia/Manila"))

# Tabs that must never be downloaded or published, whatever the config says.
BLOCKED_TABS = {"ROLES", "PARAMETER_AUTHORIZATION", "CREATION_LOG", "MODIFICATION_LOG", "BATCH_LOG"}

REGION_ORDER = ["NCR", "CAR", "I", "II", "III", "IV-A", "MIMAROPA", "IV-B", "V", "VI", "NIR",
                "VII", "VIII", "IX", "X", "XI", "XII", "XIII", "BARMM"]

# Status words -> (stage name, colour tone, order in the pipeline).
# The sheet's own status label is always shown; this only decides colour and order.
STATUS_RULES = [
    ("Rejected", "danger", 6, ["reject", "disapprov", "denied", "cancel", "withdraw"]),
    ("Released", "success", 5, ["releas", "disburs", "obligat", "paid", "sub-allot", "suballot", "saro", "naro"]),
    ("Approved", "success", 4, ["approv"]),
    ("On hold", "warning", 3, ["hold", "complian", "return", "lack", "defer", "suspend", "incomplete"]),
    ("Under evaluation", "info", 2, ["evaluat", "review", "process", "validat", "assess"]),
    ("Submitted", "info", 1, ["submit", "receiv", "request", "new", "forward", "endors", "filed"]),
    ("Draft", "neutral", 0, ["draft", "encod"]),
]
NO_STATUS = ("No status yet", "neutral", 7)

DONE_WORDS = ("accomplish", "complete", "submitted", "yes", "true", "done", "received", "✓", "ok")


# --------------------------------------------------------------------------- #
# Reading the sheet
# --------------------------------------------------------------------------- #
def rows_to_records(rows):
    """First row = column names. Returns (columns, list of dicts). Blank rows are dropped."""
    if not rows:
        return [], []
    header = [str(h).strip().lower() for h in rows[0]]
    records = []
    for row in rows[1:]:
        cells = [str(c).strip() for c in row] + [""] * (len(header) - len(row))
        if not any(cells):
            continue
        records.append({header[i]: cells[i] for i in range(len(header)) if header[i]})
    return [h for h in header if h], records


def fetch_public_csv(sheet_id, gid, tab):
    if gid is not None:
        url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=csv&gid={gid}"
    else:
        url = (f"https://docs.google.com/spreadsheets/d/{sheet_id}/gviz/tq?tqx=out:csv&sheet="
               + urllib.parse.quote(tab))
    req = urllib.request.Request(url, headers={"User-Agent": "dpwh-funding-dashboard/1.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        ctype = resp.headers.get("Content-Type", "")
        body = resp.read().decode("utf-8-sig")
    if "text/html" in ctype or body.lstrip().lower().startswith("<!doctype html"):
        raise RuntimeError("Google returned a sign-in page - the sheet is not shared as "
                           "'Anyone with the link can view'. Use a service account (GCP_SA_KEY).")
    return list(csv.reader(io.StringIO(body)))


def make_api_reader(sheet_id, key_json):
    from google.auth.transport.requests import AuthorizedSession  # installed in the workflow
    from google.oauth2 import service_account

    creds = service_account.Credentials.from_service_account_info(
        json.loads(key_json), scopes=["https://www.googleapis.com/auth/spreadsheets.readonly"])
    session = AuthorizedSession(creds)

    def read(tab, _gid):
        rng = urllib.parse.quote(f"'{tab}'")
        url = f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/values/{rng}?valueRenderOption=FORMATTED_VALUE"
        r = session.get(url, timeout=60)
        r.raise_for_status()
        return r.json().get("values", [])
    return read


def make_dir_reader(folder):
    def read(tab, _gid):
        path = os.path.join(folder, f"{tab}.csv")
        if not os.path.exists(path):
            raise FileNotFoundError(path)
        with open(path, encoding="utf-8-sig") as fh:
            return list(csv.reader(fh))
    return read


def load_tables(reader):
    tables, columns, errors = {}, {}, {}
    for tab, gid in CONFIG["tabs"].items():
        if tab.upper() in BLOCKED_TABS:
            print(f"  skipped {tab} (never published)")
            continue
        try:
            cols, recs = rows_to_records(reader(tab, gid))
            tables[tab], columns[tab] = recs, cols
            print(f"  read {tab}: {len(recs)} rows")
        except Exception as exc:  # keep going; report at the end
            tables[tab], columns[tab] = [], []
            errors[tab] = str(exc)[:300]
            print(f"  ! could not read {tab}: {exc}", file=sys.stderr)
    return tables, columns, errors


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #
def num(value):
    if value is None:
        return None
    s = str(value).strip()
    if not s or s.upper() in {"N/A", "NA", "-", "--"}:
        return None
    neg = s.startswith("(") and s.endswith(")")
    s = re.sub(r"[^\d.\-]", "", s)
    if s in {"", "-", ".", "-."}:
        return None
    try:
        n = float(s)
    except ValueError:
        return None
    return -n if neg else n


DATE_FORMATS = ["%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M",
                "%m/%d/%Y", "%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M", "%m/%d/%y",
                "%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y", "%d-%b-%Y", "%d/%m/%Y"]


def parse_date(value):
    s = str(value or "").strip()
    if not s:
        return None
    s = re.sub(r"\s+", " ", s)
    for fmt in DATE_FORMATS:
        try:
            return dt.datetime.strptime(s, fmt)
        except ValueError:
            continue
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return dt.datetime(int(m[1]), int(m[2]), int(m[3]))
    return None


def iso(d):
    return d.strftime("%Y-%m-%dT%H:%M:%S") if d else None


def pick(rec, *names):
    for n in names:
        v = rec.get(n)
        if v not in (None, ""):
            return v
    return ""


def has_col(cols, *names):
    return next((n for n in names if n in cols), None)


def classify_status(label):
    low = (label or "").lower()
    if not low:
        return NO_STATUS
    for stage, tone, order, words in STATUS_RULES:
        if any(w in low for w in words):
            return stage, tone, order
    return label.strip().title(), "neutral", 3


ACRONYMS = {"DBA", "OKB", "RD", "DO", "ECC", "CNC", "DENR", "DAO", "IO", "DUPA", "NCR", "CAR", "NIR",
            "BARMM", "MIMAROPA", "FED", "MOOE", "OSH", "DPWH", "LGU", "CY", "PM", "II", "III", "IV",
            "VI", "VII", "VIII", "IX", "XI", "XII", "XIII"}
SMALL_WORDS = {"and", "of", "to", "for", "the", "or", "by", "from", "with", "in", "on", "at", "a", "an", "fo", "yrs", "del", "de"}


def tidy(label):
    """'LAS PIÑAS-MUNTINLUPA DISTRICT ENGINEERING OFFICE' -> 'Las Piñas-Muntinlupa District Engineering Office'.
    Only ALL-CAPS text is re-cased; acronyms such as DBA, OKB, RD and DO stay in capitals."""
    s = re.sub(r"\s+", " ", (label or "").strip())
    if not s or s != s.upper():
        return s

    def fix(token, first, whole=True):
        core = re.sub(r"[^A-Za-zÑñ0-9]", "", token)
        if not core:
            return token
        if core.upper() in ACRONYMS or re.fullmatch(r"PM\d+[A-Z]?|S\d{3,4}|[A-Z]\d+", core.upper()):
            return token.upper()
        if re.fullmatch(r"\d+(ST|ND|RD|TH)", core.upper()):
            return token.lower()
        low = token.lower()
        if not first and whole and core.lower() in SMALL_WORDS:
            return low
        i = next((k for k, ch in enumerate(low) if ch.isalpha()), None)
        return low if i is None else low[:i] + low[i].upper() + low[i + 1:]

    out = []
    for n, word in enumerate(s.split(" ")):
        parts = re.split(r"([-/])", word)
        out.append("".join(p if p in "-/" else fix(p, n == 0 and j == 0, len(parts) == 1) for j, p in enumerate(parts)))
    return " ".join(out)


def strip_number(label):
    return re.sub(r"^\s*\d+[.)]\s*", "", label or "").strip()


def purpose_key(label):
    return re.sub(r"\s+", " ", (label or "").strip().upper())


# --------------------------------------------------------------------------- #
# Building the summary
# --------------------------------------------------------------------------- #
def build(tables, columns, errors=None, generated_at=None, sample=False):
    errors = errors or {}
    now = generated_at or dt.datetime.now(TZ)
    notes = []

    # ---- Fund sources -----------------------------------------------------
    sources = []
    for r in tables.get("CHOICES_FUND_SOURCE", []):
        name = pick(r, "source_description", "fund_source", "source")
        if not name:
            continue
        sources.append({"id": pick(r, "fund_source_id"), "name": name,
                        "allotment": num(pick(r, "total_allotment", "allotment")) or 0.0})
    total_allotment = sum(s["allotment"] for s in sources)

    # ---- Checklist requirements (forward-fill the purpose column) ---------
    elements, current_purpose = [], ""
    for i, r in enumerate(tables.get("CHECKLIST_ELEMENTS", [])):
        if pick(r, "choice_id", "fund_purpose"):
            current_purpose = pick(r, "choice_id", "fund_purpose")
        name = pick(r, "checklist_element")
        if not name or not current_purpose:
            continue
        elements.append({
            "id": pick(r, "checklist_element_id") or f"CE-{i + 1:03d}",
            "has_id": bool(pick(r, "checklist_element_id")),
            "purpose": current_purpose, "purpose_key": purpose_key(current_purpose),
            "name": tidy(strip_number(name)),
            "status": pick(r, "element_status").upper() or "NOT SET",
        })
    elements_by_purpose = defaultdict(list)
    for e in elements:
        elements_by_purpose[e["purpose_key"]].append(e)

    # ---- Requests + evaluation -------------------------------------------
    req_cols = columns.get("REQUESTS", [])
    src_col = has_col(req_cols, "fund_source_id", "fund_source", "source_description", "source")
    office_col = has_col(req_cols, "office_id", "office", "implementing_office")
    region_col = has_col(req_cols, "region")

    requests = {}
    for r in tables.get("REQUESTS", []):
        fid = pick(r, "fund_id")
        if not fid:
            continue
        received = parse_date(pick(r, "request_received", "date_received"))
        requests[fid] = {
            "fund_id": fid,
            "project_id": pick(r, "fund_project_id", "project_id"),
            "purpose": pick(r, "fund_purpose", "purpose") or "Unspecified",
            "requested": num(pick(r, "request_total", "amount_requested")) or 0.0,
            "received": iso(received),
            "fund_source": pick(r, src_col) if src_col else None,
            "office": pick(r, office_col) if office_col else None,
            "region": pick(r, region_col) if region_col else None,
            "evaluated": None,
            "evaluated_on": None,
        }

    for r in tables.get("EVALUATION", []):
        fid = pick(r, "fund_id")
        if not fid:
            continue
        amt = num(pick(r, "evaluated_total", "request_total", "amount_evaluated"))
        req = requests.setdefault(fid, {
            "fund_id": fid, "project_id": pick(r, "fund_project_id"),
            "purpose": pick(r, "fund_purpose") or "Unspecified", "requested": 0.0,
            "received": iso(parse_date(pick(r, "request_received"))), "fund_source": None,
            "office": None, "region": None, "evaluated": None, "evaluated_on": None})
        if amt is not None:
            req["evaluated"] = (req["evaluated"] or 0.0) + amt

    # ---- Status history: latest status per request ------------------------
    history = defaultdict(list)
    for i, r in enumerate(tables.get("FUNDING_STATUS_HISTORY", [])):
        fid = pick(r, "fund_id")
        if not fid:
            continue
        when = parse_date(pick(r, "funding_status_update", "status_date", "date"))
        history[fid].append({"seq": i, "from": pick(r, "previous_status"),
                             "to": pick(r, "current_status"), "on": iso(when), "_d": when})
    for fid, h in history.items():
        h.sort(key=lambda x: (x["_d"] or dt.datetime.min, x["seq"]))
        for x in h:
            x.pop("_d", None)
            x.pop("seq", None)

    # ---- Checklist status per request --------------------------------------
    el_by_id = {e["id"]: e for e in elements}
    el_by_name = {(e["purpose_key"], e["name"].lower()): e for e in elements}
    checks = defaultdict(dict)
    for r in tables.get("CHECKLIST_STATUS", []):
        fid = pick(r, "fund_id")
        eid = pick(r, "checklist_element_id")
        if not fid or not eid:
            continue
        status = pick(r, "checklist_status").lower()
        checks[fid][eid] = any(w in status for w in DONE_WORDS) and "missing" not in status

    docs = Counter(pick(r, "fund_id") for r in tables.get("FUNDING_DOCUMENTS", []) if pick(r, "fund_id"))

    element_tally = defaultdict(lambda: {"done": 0, "missing": 0})
    out_requests = []
    for fid, q in requests.items():
        h = history.get(fid, [])
        raw = h[-1]["to"] if h else ""
        stage, tone, order = classify_status(raw)
        reqs = elements_by_purpose.get(purpose_key(q["purpose"]), [])
        recorded = checks.get(fid, {})
        items = []
        for e in reqs:
            state = recorded.get(e["id"])
            if state is None:
                state = recorded.get(e["name"])
            items.append({"name": e["name"], "done": state})
            if state is True:
                element_tally[e["id"]]["done"] += 1
            elif state is False:
                element_tally[e["id"]]["missing"] += 1
        done = sum(1 for it in items if it["done"] is True)
        checked = sum(1 for it in items if it["done"] is not None)
        q.update({
            "status": raw.strip() or NO_STATUS[0], "stage": stage, "tone": tone, "stage_order": order,
            "status_on": h[-1]["on"] if h else None, "history": h,
            "checklist": {"done": done, "checked": checked, "total": len(items), "items": items},
            "documents": docs.get(fid, 0),
        })
        out_requests.append(q)
    out_requests.sort(key=lambda x: (x["received"] or "", x["fund_id"]), reverse=True)

    live = [q for q in out_requests if q["stage"] != "Rejected"]
    total_requested = sum(q["requested"] for q in out_requests)
    evaluated_live = sum(q["evaluated"] or 0 for q in live)
    awaiting_live = sum(q["requested"] for q in live if q["evaluated"] is None)
    approved_amt = sum((q["evaluated"] if q["evaluated"] is not None else q["requested"])
                       for q in out_requests if q["stage"] in ("Approved", "Released"))
    released_amt = sum((q["evaluated"] if q["evaluated"] is not None else q["requested"])
                       for q in out_requests if q["stage"] == "Released")
    remaining = total_allotment - evaluated_live

    # ---- Per fund source (only if requests carry a fund source) -----------
    for s in sources:
        s["share"] = s["allotment"] / total_allotment if total_allotment else 0
        if src_col:
            mine = [q for q in out_requests if q["fund_source"] in (s["id"], s["name"])]
            mine_live = [q for q in mine if q["stage"] != "Rejected"]
            s["requested"] = sum(q["requested"] for q in mine)
            s["evaluated"] = sum(q["evaluated"] or 0 for q in mine_live)
            s["remaining"] = s["allotment"] - s["evaluated"]
            s["requests"] = len(mine)

    # ---- Pipeline by status ------------------------------------------------
    pipe = {}
    for q in out_requests:
        key = q["status"]
        p = pipe.setdefault(key, {"status": key, "stage": q["stage"], "tone": q["tone"],
                                  "order": q["stage_order"], "count": 0, "requested": 0.0})
        p["count"] += 1
        p["requested"] += q["requested"]
    pipeline = sorted(pipe.values(), key=lambda p: (p["order"], -p["count"]))

    # ---- By purpose --------------------------------------------------------
    purposes = {}
    for e in elements:
        purposes.setdefault(e["purpose_key"], {"purpose": tidy(e["purpose"]), "requests": 0,
                                               "requested": 0.0, "evaluated": 0.0, "requirements": 0})
        purposes[e["purpose_key"]]["requirements"] += 1
    for q in out_requests:
        k = purpose_key(q["purpose"])
        p = purposes.setdefault(k, {"purpose": tidy(q["purpose"]), "requests": 0, "requested": 0.0,
                                    "evaluated": 0.0, "requirements": 0})
        p["requests"] += 1
        p["requested"] += q["requested"]
        p["evaluated"] += q["evaluated"] or 0
        q["purpose"] = p["purpose"]
    by_purpose = sorted(purposes.values(), key=lambda p: (-p["requested"], -p["requirements"], p["purpose"]))

    # ---- Monthly intake ----------------------------------------------------
    monthly = defaultdict(lambda: {"count": 0, "requested": 0.0})
    for q in out_requests:
        if q["received"]:
            m = q["received"][:7]
            monthly[m]["count"] += 1
            monthly[m]["requested"] += q["requested"]
    months = []
    if monthly:
        keys = sorted(monthly)
        y, mo = map(int, keys[0].split("-"))
        ey, emo = map(int, keys[-1].split("-"))
        while (y, mo) <= (ey, emo):
            k = f"{y:04d}-{mo:02d}"
            months.append({"month": k, **monthly.get(k, {"count": 0, "requested": 0.0})})
            mo += 1
            if mo > 12:
                y, mo = y + 1, 1

    # ---- Requirements (checklist) summary ----------------------------------
    requirement_groups = []
    for key, els in elements_by_purpose.items():
        requirement_groups.append({
            "purpose": tidy(els[0]["purpose"]),
            "active": all(e["status"] == "ACTIVE" for e in els),
            "status_set": any(e["status"] != "NOT SET" for e in els),
            "elements": [{"name": e["name"], "status": e["status"],
                          "done": element_tally[e["id"]]["done"],
                          "missing": element_tally[e["id"]]["missing"]} for e in els],
        })
    missing_rank = sorted(
        ({"name": e["name"], "purpose": tidy(e["purpose"]), "missing": element_tally[e["id"]]["missing"],
          "checked": element_tally[e["id"]]["done"] + element_tally[e["id"]]["missing"]}
         for e in elements if element_tally[e["id"]]["missing"] > 0),
        key=lambda x: (-x["missing"], x["name"]))[:6]
    checked_total = sum(q["checklist"]["checked"] for q in out_requests)
    done_total = sum(q["checklist"]["done"] for q in out_requests)
    complete_requests = sum(1 for q in out_requests
                            if q["checklist"]["total"] and q["checklist"]["done"] == q["checklist"]["total"])

    # ---- Offices & locations -----------------------------------------------
    offices = [{"id": pick(r, "office_id"), "office": tidy(pick(r, "office")), "region": pick(r, "region")}
               for r in tables.get("OFFICE_REF", []) if pick(r, "office")]
    region_rank = {r: i for i, r in enumerate(REGION_ORDER)}
    by_region = Counter(o["region"] for o in offices)
    offices_by_region = sorted(({"region": k, "count": v} for k, v in by_region.items()),
                               key=lambda x: region_rank.get(x["region"], 99))
    locs = tables.get("LOCATION_REF", [])
    na = lambda v: (v or "").strip().upper() in {"", "N/A", "NA"}
    location_counts = {
        "regions": len({r.get("region") for r in locs if not na(r.get("region"))}),
        "provinces": len({(r.get("region"), r.get("province")) for r in locs if not na(r.get("province"))}),
        "cities": len({(r.get("region"), r.get("province"), r.get("city_municipality"))
                       for r in locs if not na(r.get("city_municipality"))}),
        "barangays": sum(1 for r in locs if not na(r.get("barangay"))),
    }
    items = [{"id": pick(r, "item_id"), "name": tidy(pick(r, "item_description"))}
             for r in tables.get("ITEM_CATALOG", []) if pick(r, "item_description")]

    # ---- Data notes (gaps an executive or encoder should know about) -------
    if not out_requests:
        notes.append({"tone": "info", "title": "No funding requests encoded yet",
                      "text": "The REQUESTS tab has no rows yet. Pipeline, purpose and monthly views fill in automatically on the next refresh after requests are added."})
    if not src_col:
        notes.append({"tone": "warning", "title": "Requests are not tagged to a fund source",
                      "text": "REQUESTS has no fund_source_id column, so the dashboard can only show utilization for the combined allotment (CY2025 + CY2026 MOOE together). Adding fund_source_id to REQUESTS unlocks per-source balances."})
    if not office_col and not region_col:
        notes.append({"tone": "warning", "title": "Requests are not tagged to an office",
                      "text": "REQUESTS has no office_id column, so requests cannot be broken down by region or district office. Adding office_id (linked to OFFICE_REF) makes a regional breakdown possible."})
    if elements and not any(e["has_id"] for e in elements):
        notes.append({"tone": "warning", "title": "Checklist elements have no IDs",
                      "text": "CHECKLIST_ELEMENTS.checklist_element_id is blank, so CHECKLIST_STATUS rows cannot be linked to a specific requirement. Filling in the IDs makes document readiness measurable."})
    unset = sorted({tidy(g["purpose"]) for g in requirement_groups if not g["status_set"]})
    if unset:
        notes.append({"tone": "info", "title": "Some requirement lists have no status",
                      "text": "element_status is blank for: " + ", ".join(unset) + "."})
    if not tables.get("CHOICES"):
        notes.append({"tone": "info", "title": "Status choices are not defined",
                      "text": "The CHOICES tab is empty, so status labels are free text. A fixed list (e.g. Submitted, Under evaluation, On hold, Approved, Released, Rejected) keeps the pipeline chart consistent."})
    for tab, err in (errors or {}).items():
        notes.append({"tone": "danger", "title": f"Could not read {tab}", "text": err})

    # ---- Headline insights -------------------------------------------------
    insights = []
    fmt = lambda n: "₱{:,.2f}".format(n)
    if not out_requests:
        insights.append(f"The full combined allotment of {fmt(total_allotment)} is still available - no funding requests have been encoded yet.")
        if sources:
            big = max(sources, key=lambda s: s["allotment"])
            insights.append(f"{big['name']} carries {big['share']:.0%} of the combined allotment ({fmt(big['allotment'])}).")
        insights.append(f"{len(requirement_groups)} fund purposes are set up with {len(elements)} documentary requirements in total.")
    else:
        used = evaluated_live / total_allotment if total_allotment else 0
        insights.append(f"{fmt(evaluated_live)} ({used:.1%}) of the {fmt(total_allotment)} combined allotment has been evaluated; {fmt(remaining)} remains.")
        insights.append(f"{len(out_requests)} requests received for {fmt(total_requested)}; {fmt(awaiting_live)} is still awaiting evaluation.")
        top = next((p for p in by_purpose if p["requests"]), None)
        if top and total_requested:
            insights.append(f"{top['purpose']} leads demand with {fmt(top['requested'])} ({top['requested'] / total_requested:.0%} of all requested).")
        hold = sum(p["count"] for p in pipeline if p["stage"] == "On hold")
        if hold:
            insights.append(f"{hold} request{'s are' if hold != 1 else ' is'} on hold or awaiting compliance.")
        if missing_rank:
            m = missing_rank[0]
            insights.append(f"Most often missing document: {m['name']} (missing in {m['missing']} of {m['checked']} checked requests).")

    tab_rows = [{"tab": t, "rows": len(tables.get(t, [])), "ok": t not in (errors or {})}
                for t in CONFIG["tabs"] if t.upper() not in BLOCKED_TABS]

    return {
        "meta": {
            "title": CONFIG.get("dashboard_title"),
            "organization": CONFIG.get("organization"),
            "generated_at": now.isoformat(timespec="seconds"),
            "timezone": CONFIG.get("timezone"),
            "stale_after_hours": CONFIG.get("stale_after_hours", 30),
            "refresh_schedule": CONFIG.get("refresh_schedule_text"),
            "sample": sample,
            "tabs": tab_rows,
            "has_fund_source_link": bool(src_col),
            "has_office_link": bool(office_col or region_col),
        },
        "totals": {
            "allotment": total_allotment,
            "requested": total_requested,
            "evaluated": evaluated_live,
            "awaiting_evaluation": awaiting_live,
            "uncommitted": max(total_allotment - evaluated_live - awaiting_live, 0.0),
            "approved": approved_amt,
            "released": released_amt,
            "remaining": remaining,
            "requests": len(out_requests),
            "evaluated_requests": sum(1 for q in out_requests if q["evaluated"] is not None),
            "rejected_requests": sum(1 for q in out_requests if q["stage"] == "Rejected"),
            "checklist_done": done_total,
            "checklist_checked": checked_total,
            "complete_requests": complete_requests,
        },
        "fund_sources": sources,
        "pipeline": pipeline,
        "by_purpose": by_purpose,
        "monthly": months,
        "requests": out_requests,
        "requirements": requirement_groups,
        "most_missing": missing_rank,
        "offices": {"count": len(offices), "by_region": offices_by_region, "list": offices},
        "locations": location_counts,
        "items": items,
        "insights": insights,
        "notes": notes,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=os.path.join(ROOT, "data", "dashboard.json"))
    ap.add_argument("--from-dir", help="read TAB_NAME.csv files from this folder instead of Google")
    args = ap.parse_args()

    if args.from_dir:
        reader = make_dir_reader(args.from_dir)
        print(f"Reading CSV files from {args.from_dir}")
    else:
        sheet_id = os.environ.get("SHEET_ID", "").strip()
        if not sheet_id:
            sys.exit("SHEET_ID is not set. Add it under Settings > Secrets and variables > Actions.")
        key = os.environ.get("GCP_SA_KEY", "").strip()
        if key:
            print("Reading the Google Sheet with the service account")
            reader = make_api_reader(sheet_id, key)
        else:
            print("Reading the Google Sheet through its shared link")
            reader = lambda tab, gid: fetch_public_csv(sheet_id, gid, tab)

    tables, columns, errors = load_tables(reader)
    missing = [t for t in CONFIG.get("required_tabs", []) if t in errors]
    if missing:
        # Fail loudly so the last good dashboard stays online instead of an empty one.
        sys.exit(f"Stopped: could not read required tab(s) {', '.join(missing)}. The previous dashboard stays online.")

    data = build(tables, columns, errors)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    t = data["totals"]
    print(f"Wrote {args.out}: {t['requests']} requests, allotment ₱{t['allotment']:,.2f}, remaining ₱{t['remaining']:,.2f}")


if __name__ == "__main__":
    main()
