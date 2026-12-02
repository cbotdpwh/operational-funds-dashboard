# Operational Funds Status · DPWH

An executive dashboard for the **Funding Status** workbook (DbA and OKB operational
fund requests). It opens like a short presentation and every slide links to a
detail page for anyone who wants to dig in.

> **Analogy:** the workbook is the filing cabinet, GitHub Actions is the clerk who
> checks it on a timetable, and GitHub Pages is the bulletin board where the
> clean summary is pinned. Your team keeps working in the workbook; the board
> updates itself.

Live page: https://cbotdpwh.github.io/operational-funds-dashboard/

## What is inside

| Page | What it shows |
|---|---|
| **Executive summary** | Cover, amount funded vs requested, fund sources (MOOE 2025 / 2026), regions, type of funding, status pipeline, monthly intake, the largest requests still waiting, key takeaways. **Present** turns it into full-screen slides (arrow keys, Esc to exit). |
| **Fund requests** | Every project with filters (region, status, type), search, sorting and **Export CSV**. Select a control number for its details. |
| **Regions** | Requested vs funded per region, funded share and items waiting. |
| **Fund sources** | Releases by MOOE year and program. |
| **About the data** | Report date, last refresh, how every figure is calculated, and a check against the workbook's own Requests tab. |

The **DbA + OKB / DbA / OKB / Other** tabs at the top switch every page at once.

**Motion and hover.** Switching program tabs updates the page in place: numbers count to their new
values, text that changes fades out and back in, and bars and meters glide to their new length (no page
flash). The cover enters once, cards cascade in when a page opens, and panes lift and grow slightly on hover
with a faint light under the pointer. While loading, shimmering placeholders show the page's shape. The peak
month is flagged in DPWH orange. Timings come from [tasteskill](https://github.com/Leonxlnx/taste-skill)'s
motion layer (MIT) and a predictive-analytics design brief (fade + 16px rise, 80 ms cascades, 200 ms hover).
With *Reduce motion* turned on, everything shows in its final state.

## Matches the workbook

Each refresh checks 10 headline figures against the **Requests** tab (DbA and OKB requested
amount, number of requests, releases under MOOE 2025 and 2026, number funded). The
dashboard counts a **request** the same way the workbook does: one control number per region
and program. A request can cover several projects (rows).

## How it stays connected

```
Funding Status.xlsx (Google Drive) ──► GitHub Actions ──► scripts/build_data.py ──► data/dashboard.json ──► GitHub Pages
```

* Runs daily at **7:05 AM** and hourly **8:05 AM – 5:05 PM on weekdays** (Philippine time).
* Run it any time: **Actions → Refresh dashboard → Run workflow** (about 2 minutes).
* If the workbook can't be read, the run stops and the **last good page stays online**.
* **Open pages update themselves.** A dashboard left open (for example on a screen in the office)
  checks for a newer data file every 10 minutes, and whenever its tab comes back into view, then
  redraws in place with a short "Figures updated" notice. No reload needed.

### Secrets (Settings → Secrets and variables → Actions)

| Secret | What to put | Needed? |
|---|---|---|
| `FILE_ID` | The workbook's ID: the code between `/d/` and `/edit` in its link | Yes |
| `GCP_SA_KEY` | A service account's JSON key, if the workbook stays private | Optional |

The workbook must be shared as **Anyone with the link can view**, or with the service
account's email if you use `GCP_SA_KEY`.

### Never published

Subjects, sender names, remarks, SR document numbers, support DPCNs, liquidation reports and
task assignments stay in the workbook. The repository holds code only; the figures are built
fresh on GitHub and never committed.

## Changing things

| I want to… | Edit |
|---|---|
| Refresh times | `.github/workflows/refresh.yml` (cron is UTC = Philippine time − 8 h) |
| Tab names, privacy list | `dashboard.config.json` |
| How a status is grouped or a figure is calculated | `scripts/build_data.py` (`stage_of`, `reconcile`) |
| Colours, layout, wording, motion | `index.html` (DPWH tokens and motion values at the top) |

Preview on your computer:

```bash
pip install openpyxl
python scripts/build_data.py --xlsx "Funding Status.xlsx"   # writes data/dashboard.json
python -m http.server 8000                                  # open http://localhost:8000
```
