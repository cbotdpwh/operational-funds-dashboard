# Funding Status Dashboard · DPWH

An executive dashboard for the **Automated-Funding-Database** Google Sheet.
It opens like a short presentation (cover with the DPWH seal → key figures →
takeaways), and every slide links to a detail page for anyone who wants to dig in.

> **Analogy:** the Google Sheet is the filing cabinet, GitHub Actions is the
> clerk who checks it on a timetable, and GitHub Pages is the bulletin board
> where the clean summary is pinned. Encoders keep working in the sheet; the
> board updates itself.

## What is inside

| Page | What the executive sees |
|---|---|
| **Executive summary** | Cover, remaining balance, fund sources, request pipeline, demand by purpose, monthly intake, document readiness, key takeaways. Press **Present** for full-screen slides (arrow keys to move, Esc to exit). |
| **Fund sources** | Allotment per MOOE source and how the combined allotment is used. |
| **Funding requests** | Searchable, sortable table of every request; click a fund ID for its status history and checklist. **Export CSV** included. |
| **Requirements** | The documentary checklist per fund purpose and how often each document is on file. |
| **Offices & coverage** | 206 implementing offices by region, location counts and the item catalog. |
| **About the data** | Last refresh, tabs read, how each figure is calculated, and data notes. |

**Motion.** The cover enters once (the seal settles, the title rises line by line, the road
wipes in); charts grow from their baseline and key figures count up when a page opens or a slide is
shown; buttons step and press, links draw their underline, the Live/Sample pill slides. Timings and
easings are adapted from [tasteskill](https://github.com/Leonxlnx/taste-skill)'s motion layer (MIT):
150 ms hover in, 120 ms out, no bounce, transform and opacity only. Anyone who turns on
*Reduce motion* in their device settings sees every figure in its final state with no movement.

**Sample preview** (top-right switch) shows the dashboard filled with clearly
labelled `SAMPLE-####` records, so people can see what it will look like once
requests are encoded. It always opens on **Live data**.

## How it stays connected to the Google Sheet

```
Google Sheet ──(scheduled)──► GitHub Actions ──► scripts/build_data.py ──► data/dashboard.json ──► GitHub Pages
```

* Runs daily at **7:05 AM** and hourly **8:05 AM – 5:05 PM on weekdays** (Philippine time).
* Run it any time: **Actions → Refresh dashboard → Run workflow** (page updates in ~2 minutes).
* If the sheet cannot be read, the run stops and the **last good dashboard stays online**;
  the page shows "Data may be out of date" after 30 hours without a refresh.

### Privacy and safety

* The sheet link is **not** in this repository. It is stored as the secret `SHEET_ID`.
* Only these tabs are read: CHOICES_FUND_SOURCE, REQUESTS, EVALUATION, EVALUATION_ITEMS,
  FUNDING_STATUS_HISTORY, CHECKLIST_ELEMENTS, CHECKLIST_STATUS, FUNDING_DOCUMENTS,
  ITEM_CATALOG, OFFICE_REF, LOCATION_REF, CHOICES.
* **Never read or published:** ROLES (passcodes), PARAMETER_AUTHORIZATION, the BATCH /
  CREATION / MODIFICATION logs, EVALUATION_DETAILS remarks and document links.

## One-time setup (about 5 minutes)

1. **Add the sheet ID as a secret.**
   Settings → Secrets and variables → Actions → *New repository secret*
   Name: `SHEET_ID` Value: the long code in the sheet link between `/d/` and `/edit`.
2. **Turn on GitHub Pages.**
   Settings → Pages → *Build and deployment* → Source: **GitHub Actions**.
3. **Run it once.** Actions → *Refresh dashboard* → *Run workflow*.
   When the green check appears, the link is shown on the run page
   (usually `https://<your-account>.github.io/automated-funding-dashboard/`).

### Recommended: lock down the sheet

Today the sheet must be shared as *Anyone with the link can view* for the refresh
to work, which means anyone holding the link can also open the ROLES tab. To keep
the sheet private instead:

1. In Google Cloud, create a **service account**, enable the *Google Sheets API*,
   and download its JSON key.
2. Share the Google Sheet with the service account's email as **Viewer**.
3. Add the whole JSON file content as a second secret named `GCP_SA_KEY`.
4. Change the sheet's general access back to **Restricted**.

The script uses the service account automatically whenever `GCP_SA_KEY` exists.

## Changing things

| I want to… | Edit |
|---|---|
| Change the refresh times | `.github/workflows/refresh.yml` (cron lines are in UTC = Philippine time − 8 h) |
| Add or remove a tab, or change the stale-data warning | `dashboard.config.json` |
| Change how a figure is calculated | `build()` in `scripts/build_data.py` |
| Change colours, layout or wording | `index.html` (DPWH Infrastructure Light tokens at the top) |
| Rebuild the sample preview | `python scripts/make_sample.py --from-dir <folder of TAB.csv files>` |

### Preview on your own computer

```bash
SHEET_ID=your-sheet-id python scripts/build_data.py   # writes data/dashboard.json
python -m http.server 8000                             # open http://localhost:8000
```

## Data notes found on the first run

These come from the sheet's current structure and are listed on the **About the data** page:

* **REQUESTS has no `fund_source_id`.** Balances can only be shown for the combined
  CY2025 + CY2026 MOOE allotment. Add the column to see each source's balance.
* **REQUESTS has no `office_id`.** Requests cannot be shown by region or district office yet.
* **CHECKLIST_ELEMENTS has blank IDs**, so CHECKLIST_STATUS rows cannot be linked to a requirement.
* **CHOICES is empty**, so status wording is free text. A fixed list (Submitted, Under evaluation,
  On hold, Approved, Released, Rejected) keeps the pipeline consistent.

Fund-source balances, checklist linking and status colours pick these up automatically once the columns are filled in. The office column shows in each request's details; a by-region chart would be a small addition after that.
