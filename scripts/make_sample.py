#!/usr/bin/env python3
"""
make_sample.py - builds data/sample.json, the "Sample preview" the dashboard can
switch to while the real REQUESTS tab is still empty.

Analogy: a furniture showroom. The rooms (fund sources, offices, requirement
lists) are the real ones from the sheet; only the furniture (requests, amounts,
statuses) is staged so people can picture the finished house. Every staged
record is labelled SAMPLE-#### and the page shows a banner whenever it is on.

Usage:
  python scripts/make_sample.py --from-dir ./csv          (reference tabs from CSV files)
  SHEET_ID=xxxx python scripts/make_sample.py             (reference tabs from the sheet)
"""
import argparse
import datetime as dt
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_data as bd  # noqa: E402

PURPOSE_PROFILE = {  # weight, min amount, max amount (₱ millions)
    "OPERATIONAL FUND (DBA)": (11, 6, 42),
    "OPERATIONAL FUND (OKB)": (9, 3, 24),
    "MOBILIZATION": (6, 0.4, 3.5),
    "PREVENTIVE MAINTENANCE": (8, 0.3, 2.8),
    "CORRECTIVE MAINTENANCE": (6, 0.6, 6.5),
    "DRY-DOCKING AND REPAIR": (4, 12, 58),
    "DRY-DOCKING AND REPAIR - SUPPLEMENTAL": (2, 2, 14),
    "ACCESSORIES": (4, 0.2, 1.8),
}
HARD_DOCS = ("ECC/CNC", "Cost Benefit", "History of Maintenance", "Canvass", "Market Survey", "Inspection Report")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from-dir")
    ap.add_argument("--out", default=os.path.join(bd.ROOT, "data", "sample.json"))
    ap.add_argument("--count", type=int, default=56)
    args = ap.parse_args()

    if args.from_dir:
        reader = bd.make_dir_reader(args.from_dir)
    else:
        sid = os.environ["SHEET_ID"]
        reader = lambda tab, gid: bd.fetch_public_csv(sid, gid, tab)
    tables, columns, errors = bd.load_tables(reader)

    rng = random.Random(2026)
    elements, purpose = [], ""
    for r in tables["CHECKLIST_ELEMENTS"]:
        purpose = r.get("choice_id") or purpose
        if r.get("checklist_element"):
            elements.append((purpose, r["checklist_element"]))

    # Give the sample checklist IDs so statuses can link (the fix recommended for the real tab).
    ce_rows, ce_ids = [], {}
    for i, (p, name) in enumerate(elements, 1):
        eid = f"CE-{i:03d}"
        ce_rows.append({"checklist_element_id": eid, "choice_id": p, "checklist_element": name,
                        "element_status": "ACTIVE"})
        ce_ids.setdefault(p, []).append((eid, bd.tidy(bd.strip_number(name))))

    purposes = list(PURPOSE_PROFILE)
    weights = [PURPOSE_PROFILE[p][0] for p in purposes]
    start = dt.date(2026, 1, 12)
    today = dt.date(2026, 11, 27)
    requests, evaluation, history, checks, documents = [], [], [], [], []

    for n in range(1, args.count + 1):
        fid = f"SAMPLE-{n:04d}"
        p = rng.choices(purposes, weights)[0]
        _, lo, hi = PURPOSE_PROFILE[p]
        amount = round(rng.uniform(lo, hi) * 1_000_000, -3) + rng.choice([0, 250, 500, 750]) * 1.0
        received = start + dt.timedelta(days=int((today - start).days * (n / (args.count + 4)) + rng.randint(-6, 6)))
        requests.append({"fund_id": fid, "fund_project_id": f"SP-{n:04d}", "fund_purpose": p,
                         "request_total": f"{amount:,.2f}", "request_received": received.isoformat()})

        age = (today - received).days
        path = ["Submitted"]
        roll = rng.random()
        if age > 20:
            path.append("Under evaluation")
        if age > 45:
            if roll < 0.08:
                path.append("Rejected")
            elif roll < 0.22:
                path.append("On hold - for compliance")
            else:
                path.append("Approved")
                if age > 75 and rng.random() < 0.8:
                    path.append("Released")
        elif age > 30 and roll < 0.2:
            path.append("On hold - for compliance")

        d = received
        prev = ""
        for step in path:
            history.append({"update_id": str(len(history) + 1), "fund_id": fid, "previous_status": prev,
                            "current_status": step, "funding_status_update": d.isoformat()})
            prev = step
            d = min(d + dt.timedelta(days=rng.randint(6, 24)), today)

        if len(path) >= 3 or (len(path) == 2 and rng.random() < 0.4):
            evaluation.append({"fund_id": fid, "fund_project_id": f"SP-{n:04d}", "fund_purpose": p,
                               "request_total": f"{round(amount * rng.uniform(0.86, 1.0), -3):,.2f}",
                               "request_received": received.isoformat()})

        advanced = any(s in ("Approved", "Released") for s in path)
        for eid, name in ce_ids.get(p, []):
            chance = 0.97 if advanced else (0.55 if any(h in name for h in HARD_DOCS) else 0.82)
            ok = rng.random() < chance
            checks.append({"checklist_status_id": str(len(checks) + 1), "fund_id": fid,
                           "checklist_element_id": eid, "checklist_status": "ACCOMPLISHED" if ok else "MISSING",
                           "checklist_status_update": received.isoformat()})
            if ok:
                documents.append({"document_id": str(len(documents) + 1), "fund_id": fid,
                                  "document_description": name, "document_link": ""})

    tables.update({"REQUESTS": requests, "EVALUATION": evaluation, "FUNDING_STATUS_HISTORY": history,
                   "CHECKLIST_STATUS": checks, "FUNDING_DOCUMENTS": documents, "CHECKLIST_ELEMENTS": ce_rows,
                   "CHOICES": [{"choice_id": "sample"}]})
    columns["REQUESTS"] = ["fund_id", "fund_project_id", "fund_purpose", "request_total", "request_received"]

    gen = dt.datetime(2026, 11, 27, 17, 5, tzinfo=bd.TZ)
    data = bd.build(tables, columns, errors, generated_at=gen, sample=True)
    # Keep only the notes that still apply to the real schema (fund source / office links).
    data["notes"] = [n for n in data["notes"] if "tagged" in n["title"]]
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    t = data["totals"]
    print(f"Wrote {args.out}: {t['requests']} sample requests, requested ₱{t['requested']:,.2f}, evaluated ₱{t['evaluated']:,.2f}")


if __name__ == "__main__":
    main()
