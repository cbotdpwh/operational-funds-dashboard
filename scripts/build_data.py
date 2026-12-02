#!/usr/bin/env python3
"""
build_data.py - turns "Funding Status.xlsx" (Google Drive) into data/dashboard.json,
the one file the Operational Funds Status dashboard reads.

Analogy: a records clerk. On every refresh it fetches the workbook, reads the
"File" log row by row, copies only the columns that are safe to publish (never
sender names, subjects, remarks or SR numbers), checks its totals against the
workbook's own "Requests" summary, and files one tidy record list.

How it gets the workbook (first that works):
  1. Service account   - secret GCP_SA_KEY set and the file shared with that robot account.
  2. Shared link       - the file is shared as "Anyone with the link can view".
  3. Local file        - for testing: --xlsx path/to/Funding Status.xlsx

Usage:
  FILE_ID=xxxx python scripts/build_data.py --out data/dashboard.json
  python scripts/build_data.py --xlsx "Funding Status.xlsx" --out data/dashboard.json
"""
import argparse
import csv
import datetime as dt
import io
import json
import os
import re
import sys
import urllib.request
from collections import defaultdict
from zoneinfo import ZoneInfo

import openpyxl

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(ROOT, "dashboard.config.json"), encoding="utf-8") as fh:
    CONFIG = json.load(fh)
TZ = ZoneInfo(CONFIG.get("timezone", "Asia/Manila"))
UA = {"User-Agent": "dpwh-operational-funds-dashboard/1.0"}

REGION_ORDER = ["NCR", "CAR", "I", "II", "III", "IV-A", "MIMAROPA", "V", "VI", "NIR",
                "VII", "VIII", "IX", "X", "XI", "XII", "XIII", "BARMM"]

# Header text in the "File" tab -> our field name. Matching ignores case and spaces.
COLUMNS = {
    "control no": "id", "date received": "date", "project name": "project", "main dpcn": "equipment",
    "region": "region", "dba or okb": "program", "type of funding": "type",
    "as submitted (cu.m/hr)": "cap_submitted", "as evaluated (cu.m/hr)": "cap_evaluated",
    "amount requested": "requested", "amount evaluated": "evaluated", "funded under": "funded_under",
    "status": "status", "months covered (submitted)": "months_submitted",
    "months covered (evaluated)": "months_evaluated",
}

# Stage = what the status means for an executive. Order = position in the pipeline.
STAGES = {
    "For evaluation": ("info", 1, True),
    "Evaluated, awaiting funding": ("info", 2, True),
    "Evaluated, with issue": ("warning", 3, True),
    "Funded": ("success", 4, False),
    "Did not proceed": ("neutral", 5, False),
    "Not applicable": ("neutral", 6, False),
    "Duplicate": ("neutral", 7, False),
}


# --------------------------------------------------------------------------- #
# Getting the workbook
# --------------------------------------------------------------------------- #
def clean_id(value):
    """Accepts the bare ID or a whole Google link, with stray spaces or quotes."""
    v = str(value or "").strip().strip('"\'').strip()
    m = re.search(r"/d/([A-Za-z0-9_-]{20,})", v) or re.search(r"[?&]id=([A-Za-z0-9_-]{20,})", v)
    return m.group(1) if m else v


def looks_like_xlsx(data):
    return data[:2] == b"PK"


def download_shared(file_id):
    urls = [
        f"https://drive.usercontent.google.com/download?id={file_id}&export=download&confirm=t",
        f"https://drive.google.com/uc?export=download&id={file_id}",
        f"https://docs.google.com/spreadsheets/d/{file_id}/export?format=xlsx",
    ]
    last = "no response"
    for url in urls:
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=90) as resp:
                data = resp.read()
            if looks_like_xlsx(data):
                return data
            last = "Google returned a web page instead of the file"
        except Exception as exc:  # try the next address
            last = str(exc)
    raise RuntimeError("Could not download the workbook through its shared link (" + last + "). "
                       "Share it as 'Anyone with the link can view' or use a service account (GCP_SA_KEY).")


def download_service_account(file_id, key_json):
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2 import service_account

    creds = service_account.Credentials.from_service_account_info(
        json.loads(key_json), scopes=["https://www.googleapis.com/auth/drive.readonly"])
    session = AuthorizedSession(creds)
    r = session.get(f"https://www.googleapis.com/drive/v3/files/{file_id}?alt=media&supportsAllDrives=true", timeout=90)
    if r.status_code == 403 and "fileNotDownloadable" in r.text:  # a native Google Sheet: export it instead
        r = session.get(f"https://www.googleapis.com/drive/v3/files/{file_id}/export?mimeType="
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", timeout=90)
    r.raise_for_status()
    return r.content


def fetch_allotments(sheet_id):
    cfg = CONFIG.get("allotments", {})
    if not cfg.get("enabled") or not sheet_id:
        return []
    url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=csv&gid={cfg['gid']}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as resp:
        body = resp.read().decode("utf-8-sig")
    if body.lstrip().lower().startswith("<!doctype html"):
        raise RuntimeError("allotment sheet is not shared by link")
    out = []
    for row in csv.DictReader(io.StringIO(body)):
        name = (row.get("source_description") or "").strip()
        amount = num(row.get("total_allotment"))
        if name and amount:
            out.append({"source": name, "funded_under": cfg.get("map", {}).get(name, name), "allotment": amount})
    return out


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #
def norm(s):
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


def num(v):
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    if s.upper() in {"", "N/A", "NA", "-", "--", "NONE"}:
        return None
    s = re.sub(r"[^\d.\-]", "", s)
    try:
        return float(s) if s not in {"", "-", "."} else None
    except ValueError:
        return None


def text(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = re.sub(r"\s+", " ", str(v)).strip()
    return "" if s in {"-", "--"} else s


def to_date(v):
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    s = text(v)
    for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%m.%d.%Y", "%d %b %Y", "%B %d, %Y"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None


def region_code(v):
    s = text(v).upper().replace("REGION", "").strip()
    s = re.sub(r"\s*-\s*", "-", s)
    return s or "Unspecified"


def clean_type(v):
    """'Labor Only' -> 'Labor'; blank or N/A -> 'Not specified'."""
    s = re.sub(r"\s+only$", "", text(v), flags=re.I).strip()
    return "Not specified" if s.upper() in {"", "N/A", "NA", "UNSPECIFIED"} else s


def program_of(v):
    s = text(v).upper()
    return "DbA" if s == "DBA" else "OKB" if s == "OKB" else "Other"


def stage_of(status, funded_under, evaluated):
    st, fu = norm(status), norm(funded_under)
    if fu.startswith("duplicate"):
        return "Duplicate"
    if st == "funded":
        return "Funded"
    if "did not proceed" in st:
        return "Did not proceed"
    if "with issue" in st:
        return "Evaluated, with issue"
    if st in {"n/a", "na", "not applicable"} or fu == "not applicable":
        return "Not applicable"
    if "not yet evaluated" in st:
        return "For evaluation"
    if evaluated:
        return "Evaluated, awaiting funding"
    return "For evaluation"


# --------------------------------------------------------------------------- #
# Reading the workbook
# --------------------------------------------------------------------------- #
def read_log(wb):
    name = CONFIG["workbook"]["log_tab"]
    ws = wb[name] if name in wb.sheetnames else wb.worksheets[0]
    rows = list(ws.iter_rows(values_only=True))
    hdr_i = next(i for i, r in enumerate(rows[:15]) if any(norm(c) == "control no" for c in r))
    header = [norm(c) for c in rows[hdr_i]]
    idx = {COLUMNS[h]: i for i, h in enumerate(header) if h in COLUMNS}
    missing = [k for k in ("id", "region", "program", "requested", "status") if k not in idx]
    if missing:
        raise RuntimeError(f"'{name}' tab is missing columns: {missing}")

    title = " ".join(text(c) for c in rows[0] if c) if hdr_i > 0 else ""
    m = re.search(r"as of\s*([\d/.\-]+)", title, re.I)
    as_of = to_date(m.group(1)) if m else None
    ref = re.search(r"ref\.?\s*no\.?\s*([\w\-]+(?:,\s*\d{4})?)", title, re.I)

    records = []
    for r in rows[hdr_i + 1:]:
        get = lambda k: r[idx[k]] if k in idx and idx[k] < len(r) else None
        if not any(c not in (None, "") for c in r):
            continue
        if not text(get("id")) and not text(get("project")) and num(get("requested")) is None:
            continue
        d = to_date(get("date"))
        requested, evaluated = num(get("requested")), num(get("evaluated"))
        stage = stage_of(get("status"), get("funded_under"), evaluated)
        tone, order, is_open = STAGES[stage]
        records.append({
            "id": text(get("id")) or "—",
            "date": d.isoformat() if d else None,
            "project": text(get("project")) or "—",
            "equipment": text(get("equipment")),
            "region": region_code(get("region")),
            "program": program_of(get("program")),
            "type": clean_type(get("type")),
            "cap_submitted": num(get("cap_submitted")),
            "cap_evaluated": num(get("cap_evaluated")),
            "requested": requested,
            "evaluated": evaluated,
            "funded_under": text(get("funded_under")) or "",
            "status": text(get("status")) or "",
            "stage": stage, "tone": tone, "order": order, "open": is_open,
        })
    return records, as_of, (ref.group(1) if ref else ""), title


def read_summary(wb):
    """The workbook's own 'Requests' totals, used only to prove our figures match."""
    name = CONFIG["workbook"]["summary_tab"]
    if name not in wb.sheetnames:
        return {}
    rows = list(wb[name].iter_rows(values_only=True))
    out, section, header = {}, None, None
    for r in rows:
        first = norm(r[0] if r else "")
        if first.startswith("dba"):
            section = "DbA"
        elif first.startswith("okb"):
            section = "OKB"
        elif first == "region":
            header = [norm(c) for c in r]
        elif first == "total" and section and header:
            def col(label):
                i = next((k for k, h in enumerate(header) if h == label), None)
                return num(r[i]) if i is not None else None
            out[section] = {
                "requested": col("total requests - operational resources"),
                "requests": col("no. of fund requests"),
                "released_2025": col("amount released [mooe-2025]"),
                "released_2026": col("amount released [mooe - 2026]"),
                "released_count": (col("no. of fund released [2025]") or 0) + (col("no. of fund released [2026]") or 0),
            }
    return out


def reconcile(records, summary):
    checks = []
    for prog, s in summary.items():
        rr = [x for x in records if x["program"] == prog and x["id"] != "—"]
        mine = {
            "requested": sum(x["requested"] or 0 for x in rr),
            "requests": len({(x["id"], x["region"]) for x in rr}),
            "released_2025": sum(x["evaluated"] or 0 for x in rr if x["stage"] == "Funded" and norm(x["funded_under"]) == "mooe - 2025"),
            "released_2026": sum(x["evaluated"] or 0 for x in rr if x["stage"] == "Funded" and norm(x["funded_under"]) == "mooe - 2026"),
            "released_count": sum(len({(x["id"], x["region"]) for x in rr if x["stage"] == "Funded" and norm(x["funded_under"]) == fu})
                                  for fu in ("mooe - 2025", "mooe - 2026")),
        }
        for k, theirs in s.items():
            if theirs is None:
                continue
            checks.append({"program": prog, "figure": k, "sheet": theirs, "dashboard": mine[k],
                           "ok": abs(theirs - mine[k]) < 1.0})
    return checks


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=os.path.join(ROOT, "data", "dashboard.json"))
    ap.add_argument("--xlsx", help="read a local copy of the workbook instead of Google Drive")
    args = ap.parse_args()

    notes = []
    if args.xlsx:
        with open(args.xlsx, "rb") as fh:
            blob = fh.read()
        print(f"Reading {args.xlsx}")
    else:
        file_id = clean_id(os.environ.get("FILE_ID", ""))
        if not file_id:
            sys.exit("FILE_ID is empty. Add a repository secret named FILE_ID under Settings > Secrets and "
                     "variables > Actions > Secrets tab > New repository secret, with the workbook's ID as its value.")
        print(f"FILE_ID received ({len(file_id)} characters)")
        key = os.environ.get("GCP_SA_KEY", "").strip()
        try:
            blob = download_service_account(file_id, key) if key else download_shared(file_id)
        except Exception as exc:
            sys.exit(f"Stopped: {exc} The previous dashboard stays online.")
        print(f"Downloaded the workbook ({len(blob) // 1024} KB)")

    wb = openpyxl.load_workbook(io.BytesIO(blob), data_only=True, read_only=False)
    records, as_of, ref, title = read_log(wb)
    summary = read_summary(wb)
    checks = reconcile(records, summary)
    if checks and not all(c["ok"] for c in checks):
        bad = ", ".join(f"{c['program']} {c['figure']}" for c in checks if not c["ok"])
        notes.append({"tone": "warning", "title": "Some totals differ from the workbook's Requests tab",
                      "text": f"Check: {bad}. The dashboard counts every row of the File tab; the Requests tab may be using an older range."})

    allotments = []
    try:
        allotments = fetch_allotments(clean_id(os.environ.get("SHEET_ID", "")))
    except Exception as exc:
        notes.append({"tone": "info", "title": "MOOE allotments not loaded", "text": str(exc)[:200]})

    unclassified = sum(1 for x in records if x["program"] == "Other")
    if unclassified:
        notes.append({"tone": "info", "title": f"{unclassified} rows are neither DbA nor OKB",
                      "text": "Mostly procurement of new equipment. They appear under the Other tab and are left out of the DbA + OKB totals, as in the workbook's Requests summary."})
    no_region = sum(1 for x in records if x["region"] == "Unspecified")
    if no_region:
        notes.append({"tone": "info", "title": f"{no_region} rows have no region", "text": "They are counted in totals but not in the regional view."})

    now = dt.datetime.now(TZ)
    data = {
        "meta": {
            "title": CONFIG.get("dashboard_title"), "organization": CONFIG.get("organization"),
            "generated_at": now.isoformat(timespec="seconds"),
            "report_as_of": as_of.isoformat() if as_of else None, "reference": ref,
            "stale_after_hours": CONFIG.get("stale_after_hours", 30),
            "refresh_schedule": CONFIG.get("refresh_schedule_text"),
            "rows": len(records), "region_order": REGION_ORDER,
            "stages": [{"stage": k, "tone": v[0], "order": v[1], "open": v[2]} for k, v in STAGES.items()],
        },
        "records": records,
        "allotments": allotments,
        "reconciliation": checks,
        "notes": notes,
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))
    ok = sum(c["ok"] for c in checks)
    print(f"Wrote {args.out}: {len(records)} rows, report as of {as_of}, reconciliation {ok}/{len(checks)} figures match")


if __name__ == "__main__":
    main()
