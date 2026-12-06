# 🍁 Maple Tracker — MapleStory GMS progression tracker

Automatic daily tracking of **MapleStory GMS (EU/NA)** characters: history stored in **SQLite**,
analysed in **Jupyter notebooks**, and shown on an interactive **web dashboard** (GitHub Pages) and an **Excel workbook**.
On top of personal progression, it answers three community questions: *how fast do I level compared with
players of my class?*, *do events really speed me up?* and *who plays what at endgame?*

![Python](https://img.shields.io/badge/Python-3.11+-3776AB) ![SQLite](https://img.shields.io/badge/SQLite-window%20functions-003B57) ![GitHub Actions](https://img.shields.io/badge/GitHub%20Actions-daily%20%26%20weekly-2088FF) ![Chart.js](https://img.shields.io/badge/Chart.js-dashboard-FF6384)

---

## What is tracked

| Data | Source | Frequency |
|---|---|---|
| Level, EXP in level, **EXP %**, lifetime EXP | Nexon overall ranking | daily |
| **EXP gained / day** (computed), level-up projections | SQL + EXP table | daily |
| **Overall**, **world** and **class** rank (+ change) | Nexon rankings | daily |
| EXP gained this week / month | Nexon weekly / monthly ranking | daily |
| **Legion** level, raid power, rank · **achievement** score · **fame** | Nexon rankings | daily |
| **Class peers**: the ~100 characters ranked around each of yours | Nexon class ranking | daily |
| **GMS demographics**: Lv 260/270/280/290/300 counts per class & world | Nexon class & world rankings | weekly |
| **Culvert**, **Flag Race** | ✍️ entered by hand (no public source) | weekly |
| **Events** (EXP boosts, Burning, patches) | ✍️ `config/events.json` | when they happen |

## Analysis projects

| Notebook | Question | Methods |
|---|---|---|
| `01_progression.ipynb` | How am I progressing, when will I hit the next level / 300? | SQL window functions, rolling means, weekday profile, projection with uncertainty band |
| `02_class_benchmark.ipynb` | Am I faster than players of my class at my level? | Percentiles, bootstrap CI, Wilcoxon signed-rank test |
| `03_event_impact.ipynb` | Do events really increase my EXP/day? | Mann-Whitney U, bootstrap ratio of medians, log-linear model adjusted for weekends, interrupted time series |
| `04_gms_demographics.ipynb` | Which classes dominate endgame, how deep is each class, Luna vs Solis? | Interpolation search over leaderboards, shares & ranks, chi-square test, week-over-week growth |

Notebooks fall back to a clearly labelled **simulated** database until enough real history exists.

## Architecture

```mermaid
flowchart LR
    A[Nexon GMS public<br/>ranking API] -->|daily: collect + peers| B[(SQLite<br/>data/maplestory.db)]
    A -->|weekly: demographics| B
    F[GitHub form / CLI] -->|Culvert, Flag Race| B
    E[config/events.json] --> C
    B -->|SQL views| C[python -m tracker export]
    C --> D[docs/data/*.json<br/>→ GitHub Pages dashboard]
    C --> X[data/export/*.xlsx · *.csv]
    B --> N[notebooks/01-04]
```

```
maplestory-tracker/
├── .github/workflows/          ← daily snapshot, weekly GMS insights, weekly entry form, add a character
├── config/characters.json      ← tracked characters
├── config/events.json          ← in-game events (for the event-impact analysis)
├── tracker/                    ← Python package
│   ├── nexon.py                ranking API client (rate-limit aware)
│   ├── collector.py            8 boards → 1 snapshot / character / day
│   ├── insights.py             class peers + GMS demographics (interpolation search)
│   ├── db.py                   SQLite schema + analysis views
│   ├── levels.py               EXP table 1→300, %, projections
│   ├── export.py               dashboard JSON, Excel, CSV
│   └── demo.py                 simulated history (separate database)
├── data/                       ← database + exports (committed by the bot)
├── docs/                       ← the website (GitHub Pages)
├── notebooks/                  ← 01 → 04
└── tests/                      ← pytest, real API payloads as fixtures
```

## Quick start (local)

```bash
pip install -r requirements-notebooks.txt     # or requirements.txt for collection only

python -m tracker update                      # today's snapshot + class peers + exports
python -m tracker demographics                # weekly GMS counts (~45 min, resumable)
python -m tracker weekly -c Saffronyx --culvert 61500 --flag 1000
python -m tracker add-character MyAlt --region eu --label Mule
python -m tracker demo                        # simulated data to try the dashboard

python -m http.server -d docs 8000            # → http://localhost:8000
python -m pytest -q
```

## Run it on GitHub (fully automatic)

1. **Make sure the `.github` folder is in the repository** (see *Troubleshooting* below).
2. **Settings → Actions → General → Workflow permissions**: tick *Read and write permissions*.
3. **Settings → Pages**: *Deploy from a branch*, branch `main`, folder **`/docs`**.
4. **Actions → Daily snapshot → Run workflow** for the first run; it then runs every day at 19:37 UTC.
5. **Actions → Weekly GMS insights → Run workflow** once to fill the GMS Insights tab (Mondays afterwards).
6. The site lives at `https://<user>.github.io/maplestory-tracker/`.

**Weekly Culvert**: *Actions → Weekly entry → Run workflow* (works from the GitHub mobile app).
**New character**: *Actions → Add a character → Run workflow* — the name is checked against the rankings first.
**Events**: add a line to `config/events.json`, e.g. `{"name": "Winter Countdown", "start": "2026-12-17", "end": "2027-01-13", "type": "event"}`.

## Troubleshooting

**The Actions tab shows no workflow.** GitHub only reads workflows from `.github/workflows/` at the root of the
repository. Folders starting with a dot are *hidden* on Windows and macOS, so they are silently skipped when you
drag files onto the GitHub upload page. Fix: show hidden files (Windows Explorer: *View → Show → Hidden items*;
macOS Finder: `Cmd + Shift + .`) and upload the `.github` folder, or create each file on GitHub with
*Add file → Create new file* and type the full path, e.g. `.github/workflows/daily.yml`.
Using `git push` or GitHub Desktop avoids the problem entirely.

**HTTP 403 from Nexon.** The ranking API has a firewall that blocks bursts (observed after ~600 fast parallel calls).
The collector stays at ~1 call/second and backs off up to 2 minutes on refusal; the demographics job is resumable.
If you get blocked, wait an hour before retrying.

## Database

| Table / view | Grain | Content |
|---|---|---|
| `characters` | 1 / character | region, world, class, avatar, first/last snapshot |
| `snapshots` | 1 / character / day | every collected metric (key: character + date) |
| `weekly_manual` | 1 / character / week | Culvert, Flag Race, note (week = Monday) |
| `class_peers` | 1 / peer / day | the ~100 class-leaderboard neighbours of each character |
| `demographics` | 1 / class or world / week | ranked characters and Lv 260/270/280/290/300 counts |
| `v_progress` | 1 / character / day | + `level_decimal`, `exp_gained`, `exp_per_day` (`LAG` window functions) |
| `v_peer_gains` | 1 / peer / day | peers' EXP gained between two captures |
| `v_latest`, `v_level_ups` | — | latest snapshot, first day of each level |

Lifetime EXP (`total_exp` = EXP needed to reach the level + EXP inside the level) keeps the daily gain exact
across level-ups and lets the demographics search work on a smooth quantity.

## Sources & limits

- **API**: `https://www.nexon.com/api/maplestory/ranking/v1/no-auth/{eu|na}/{overall|world|job|legion|achievement|fame}` —
  undocumented, no key, used by the official rankings page (checked 6 Dec 2026). `page_index` is a *start rank*
  (10 rows per call). It may change without notice: `tests/` and `data/last_run.json` help diagnose.
- Rankings refresh once a day; a character absent from them (too low, renamed, banned) cannot be tracked.
- **EXP table**: whackybeanz.com (KMS table; the GMS difference is negligible).
- **Demo data** (`python -m tracker demo`) lives in `data/demo.db` and is never mixed with real data;
  the dashboard shows a "Demo mode" banner and notebooks stamp "simulated data" on every chart.
