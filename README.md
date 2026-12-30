<p align="center"><img src="docs/assets/icon.svg" width="88" alt="Maple Tracker icon"></p>

<h1 align="center">Maple Tracker</h1>

<p align="center">
  MapleStory GMS progression tracker — daily snapshots, SQLite history, Jupyter analysis and an interactive dashboard.<br>
  <sub>© 2026 Tony WENG · All rights reserved · see <a href="LICENSE">LICENSE</a></sub>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.11+-3776AB" alt="Python">
  <img src="https://img.shields.io/badge/SQLite-window%20functions-003B57" alt="SQLite">
  <img src="https://img.shields.io/badge/GitHub%20Actions-daily%20%26%20weekly-2088FF" alt="GitHub Actions">
  <img src="https://img.shields.io/badge/Chart.js-dashboard-FF6384" alt="Chart.js">
  <img src="https://img.shields.io/badge/license-All%20rights%20reserved-lightgrey" alt="License">
</p>

---

Automatic daily tracking of **MapleStory GMS (EU/NA)** characters: history stored in **SQLite**, analysed in
**Jupyter notebooks**, and shown on an interactive **web dashboard** (GitHub Pages) and an **Excel workbook**.
On top of personal progression, it answers two community questions: *how fast do I level compared with players
of my class?* and *who plays what at endgame?*

## What is tracked

| Data | Source | Frequency |
|---|---|---|
| Level, EXP in level, **EXP %**, lifetime EXP | Nexon overall ranking | daily |
| **EXP gained / day** (computed), level-up projections | SQL + EXP table | daily |
| Rank **overall**, **in the world**, **in the class** (GMS region) and **in the class within the world** | Nexon rankings | daily |
| The **2 characters above and below** you on each of those 4 leaderboards | Nexon rankings | daily |
| EXP gained this week / month | Nexon weekly / monthly ranking | daily |
| **Legion** level, raid power, rank (shared by every character of the account, see below) · **achievement** score · **fame** | Nexon rankings | daily |
| **Class peers**: the ~100 characters ranked around each of yours | Nexon class ranking | daily |
| **GMS demographics**: Lv 260/270/280/285/290/295/300 counts per class and world | Nexon class & world rankings | weekly |
| **Leaderboard departures**: every Lv 290+ character of each world, listed by name | Nexon world rankings | weekly |
| **Culvert score** | ✍️ entered by hand (no public source) | weekly |

## Dashboard

- **Characters** — compact selector (can be **pinned** so it follows you down the page; its **+** card opens
  the *Add a character* form on GitHub; **Reorder** changes the order of the characters, kept by your browser), then
  a menu of six pages. The page stays open when you switch character, and each one has its own link (`&page=rivals`).
  - **Overview** — level & EXP bar, progress and ranking tiles, level and EXP-per-day charts.
  - **Activity** — EXP calendar (GitHub-style grid, one column per GMS week, colours scaled on your own days, level-ups
    ringed; active days, streaks, best day), full history with CSV download, level-ups.
  - **Rankings** — the 4 leaderboards over time, with your neighbours.
  - **Rivals** — the 3 characters just above you in your class ranking **of your own world** (Solis players only for a
    Solis character, with their Solis class rank) and the 2 just below: EXP gap, their pace, when you pass them
    (or they pass you), the gap over the last 2 weeks; and the class benchmark.
  - **Goals** — level forecast with a band (earliest date at your fastest 7-day pace, latest at your slowest one over the
    last 30 days, expected at your usual pace) and **editable goals** (change the goal level, the daily EXP, the time
    or the date and the others are recomputed; saved in your browser).
  - **Culvert** — entry form and weekly scores.
- **Date range** — one control above the charts (**7D** by default · 14D · 30D · 3M · 6M · 1Y · All) sets the daily charts of
  the page at once; it is mirrored in the pinned bar and remembered by your browser. Options longer than the
  history so far are dimmed (they show the same as *All*). The weekly Culvert chart always shows every week entered.
- **Compare** — EXP per day of every character on one chart, each one's share of the period's EXP (doughnut),
  Culvert per week side by side (grouped bars) and a summary table; the period selector can be **pinned**.
- **Recap** — the GMS week (Thursday → Wednesday) in one page, opening on the **week in progress**: EXP of the
  account and of each character, EXP per day, level-ups, Culvert, active days, class rank moves and automatic
  highlights; ‹ › to browse past weeks. A week in progress is compared with the same days of the previous week,
  and only when those days were all tracked.
  A second page, *Month*, sums up a calendar month the same way: EXP and levels, active days and longest streak, best day, class rank
  moves, Culvert scores and growth, one small calendar per character, compared with the same days of the month before.
- **Analysis** — one page per analysis project, each starting from a question; the first page lists them all with their main
  result, those shown in other tabs included.
  - *Forecast accuracy*: past days are replayed to compare six ways of forecasting EXP with what really happened, for
    the ~400 class neighbours and for each of your characters, over 1 to 30 days; also checks the ETA range.
  - *Player profiles*: the same players sorted into rhythms (inactive, occasional, regular, daily) by their share of active
    days over up to 28 days, with the number of players, EXP and class / world split of each. Nobody is named.
- **Data health** — opened by the coloured dot next to the update time: seven checks (late or missing snapshots, missing values,
  class neighbours, weekly counts, impossible values, Culvert weeks not entered), a coverage grid per character, the time at
  which Nexon's new data shows up, and the size of the database.
- **Demographics** — endgame population per class and world (Lv 260+ to 300), with a level selector that can be
  **pinned**, on four pages: *Overview* (key figures, worlds, your characters), *Classes*, *Trends* and *Departures*. The change since the previous week (▲ ▼) is shown on every count, with the classes that moved most.
  The change is a *net* one: characters who reached the level minus characters who left the leaderboards
  (deleted or banned), so a small drop is real, not a bug. A level bracket added mid-week is filled in
  without recounting the levels already measured that week (one week = one day of measurement).
  **Class trends**: share (or number) of each class at the selected level, week after week, with the classes
  rising and falling most. **Leaderboard departures**: the weekly job lists every Lv 290+ character of each world
  (~180 extra requests in EU); a name missing the next week has left the rankings (deleted or banned — a level
  never goes down). Likely renames (same class, world and EXP) are matched and counted apart. Per world and per class.
- Light / dark theme, phone layout.

## Analysis notebooks

| Notebook | Question | Methods |
|---|---|---|
| `01_progression.ipynb` | How am I progressing, when will I hit the next level / 300? | SQL window functions, rolling means, weekday profile, projection with uncertainty band |
| `02_class_benchmark.ipynb` | Am I faster than players of my class at my level? | Percentiles, bootstrap CI, Wilcoxon signed-rank test |
| `03_gms_demographics.ipynb` | Which classes dominate endgame, how deep is each class, Luna vs Solis? | Interpolation search over leaderboards, shares & ranks, chi-square test, week-over-week growth |

They run on the tracker's own database, and say so when the history is still too short for solid conclusions.

## Architecture

```mermaid
flowchart LR
    A[Nexon GMS public<br/>ranking API] -->|daily, several runs: snapshot, neighbours, peers| B[(SQLite<br/>data/maplestory.db)]
    A -->|Thursdays 00:23 UTC: demographics| B
    F[GitHub form / CLI] -->|Culvert| B
    B -->|SQL views| C[python -m tracker export]
    C --> D[docs/data/*.json<br/>→ GitHub Pages dashboard]
    C --> X[data/export/*.xlsx · *.csv]
    B --> N[notebooks/01-03]
```

```
maplestory-tracker/
├── .github/workflows/          daily snapshot · weekly GMS insights · Discord recap · weekly entry form · add a character
├── config/characters.json      tracked characters
├── config/culvertignore.txt    characters left out of the Culvert views
├── tracker/                    Python package
│   ├── nexon.py                ranking API client (rate-limit aware)
│   ├── collector.py            9 boards + leaderboard neighbours → 1 snapshot / character / day
│   ├── insights.py             class peers + GMS demographics (interpolation search)
│   ├── db.py                   SQLite schema, migrations, analysis views
│   ├── analysis.py             analysis projects: forecast accuracy, player profiles
│   ├── health.py               data health report
│   ├── notify.py               Discord newspaper: sending
│   ├── journal.py              … its contents
│   ├── frontpage.py            … its pictures (Pillow)
│   ├── fonts/                  Lora and Instrument Sans (SIL Open Font License, texts included)
│   ├── levels.py               EXP table 1→300, %, projections
│   └── export.py               dashboard JSON, Excel, CSV
├── data/                       database + exports (committed by the bot)
├── docs/                       the website (GitHub Pages)
├── notebooks/                  01 → 03
└── tests/                      pytest, real API payloads as fixtures
```

## Quick start (local)

```bash
pip install -r requirements-notebooks.txt     # or requirements.txt for collection only

python -m tracker update                      # today's snapshot + neighbours + class peers + exports
python -m tracker demographics --budget 90    # weekly GMS counts (resumable within the week)
python -m tracker weekly -c Saffronyx --culvert 61500
python -m tracker add-character MyAlt --region eu --label Mule

python -m http.server -d docs 8000            # → http://localhost:8000
python -m pytest -q
```

## Run it on GitHub (fully automatic)

### One-time setup

1. Make sure the **`.github` folder** is in the repository (see [Troubleshooting](#troubleshooting)).
2. **Settings → Actions → General → Workflow permissions**: select *Read and write permissions*.
3. **Settings → Pages**: *Deploy from a branch*, branch `main`, folder **`/docs`**.
4. **Actions → Daily snapshot → Run workflow** to take the first snapshot.
5. **Actions → Weekly GMS insights → Run workflow** once to fill the Demographics tab.
6. Open the site at `https://<your-user>.github.io/maplestory-tracker/`.

### Schedules

| Workflow | When | What it does |
|---|---|---|
| Daily snapshot | every day at **14:37, 17:37, 20:37, 23:37** and **01:37 UTC** — **one snapshot per day** | 9 leaderboards + neighbours + class peers for every character, then exports |
| Weekly GMS insights | **Thursdays, 00:23 UTC** (+ catch-up passes, see below) | class & world demographics |

GitHub starts scheduled runs on a best-effort basis: they can be late (by hours at busy times) or dropped
altogether, the start of each hour being the worst. Nexon, for its part, refreshes its rankings once a day at a
time that varies (some time in the afternoon UTC). So the daily job runs **several times a day** at off-peak
minutes and keeps **one snapshot per day**:

- each run replaces the day's snapshot, so the last run of the day is the one kept;
- a run that finds nothing new at Nexon (no tracked character changed since the last stored snapshot) writes
  nothing, skips the exports and commits nothing — so there is never a copy of yesterday's figures filed under
  today, which would show a false 0 EXP day;
- a run between 00:00 and 03:00 UTC belongs to the previous day (01:37 is that day's last chance).

Commits are named after the day they belong to, e.g. `data: snapshot 2026-12-08 (run 23:37 UTC)`. The workflows
share one data lock: on Thursdays the weekly job waits for the daily snapshot to finish.

### Reliable schedule with an external trigger (recommended)

On a small repository, GitHub drops most scheduled runs or starts them hours late. A free external scheduler
can start the workflows on time through the GitHub API — exactly like the *Run workflow* button. The schedules
above stay as a backup (a duplicate run finds nothing new and commits nothing).

1. **Token** — GitHub → *Settings → Developer settings → Personal access tokens → Fine-grained tokens →
   Generate new token*: repository access **Only select repositories → maplestory-tracker**, permission
   **Repository permissions → Actions: Read and write**, nothing else. Copy it (shown once). Note its expiry date.
2. **Scheduler** — on [cron-job.org](https://cron-job.org) (free), create a job per workflow:

   | | Daily snapshot | Weekly GMS insights |
   |---|---|---|
   | URL | `https://api.github.com/repos/<user>/maplestory-tracker/actions/workflows/daily.yml/dispatches` | `…/workflows/weekly-insights.yml/dispatches` |
   | Schedule (UTC) | every day at 14:37, 17:37, 20:37, 23:37, 01:37 | Thursday 00:23, 06:23, 12:23, 18:23 |
   | Method / body | `POST` · `{"ref":"main"}` | `POST` · `{"ref":"main"}` |
   | Headers | `Accept: application/vnd.github+json` · `Authorization: Bearer <token>` · `X-GitHub-Api-Version: 2022-11-28` · `Content-Type: application/json` | same |

   A successful call answers **HTTP 204** and a run appears in the Actions tab.
3. Before the token expires, generate a new one and paste it in both jobs.

The token can only start, cancel and read workflow runs of this repository: it cannot change the code or data.

### Discord newspaper (optional)

| Edition | When | Contents |
|---|---|---|
| 📰 **The Maple Daily** | every day at 10:00, Paris time, about the day before | a front page drawn for the day, the headlines (level-ups, rivals overtaken or overtaking), one card per character (EXP, progress, class rank **in its world**), what is coming up |
| 📅 **The Maple Weekly** | Thursday at 10:00, about the GMS week that just ended | the same for the week, with the Culvert scores and the best days |

The front page leads with the main news: a level-up first, then a rival overtaken, then a record day. When no class
neighbour gained any EXP either, the paper says that Nexon did not refresh its rankings, instead of calling it a day off.

1. **Webhook** — on your own Discord server: channel settings → *Integrations → Webhooks → New Webhook → Copy Webhook URL*.
   Anyone who has this address can post in the channel: never put it in a file, an issue or a screenshot.
2. **Secret** — on GitHub: *Settings → Secrets and variables → Actions → New repository secret*, name
   `DISCORD_WEBHOOK_URL`, value = the address.
3. **Test** — *Actions → Discord recap → Run workflow → test*.
4. **On time** — on cron-job.org, copy the *Daily snapshot* job, replace `daily.yml` with `discord.yml` in the address, and set
   it to every day at 10:00 with the time zone **Europe/Paris** (summer time is then handled).
   The workflow's own schedule (10:20 and 11:50) is the backup.

`data/notified.json` remembers what was sent: a second run sends nothing twice. Without the secret, nothing is sent and
nothing fails. To stop the paper, delete the secret; if the address leaks, delete the webhook in Discord.

**Legion is account-wide.** Nexon's Legion board lists only one character per account (the one that represents
it) and reports 0 for everyone else, so only that character gets Legion data from Nexon. Tracked characters on
the same region and world are treated as one account: they get the representative's Legion level, raid power and
rank (the dashboard shows *via <name>*), past snapshots included. If you track characters of **several accounts on
the same world**, give them an `"account"` value in `config/characters.json` (e.g. `"account": "main"` /
`"account": "second"`); without it, two ranked characters on one world are ambiguous and nothing is shared.

**How the weekly job copes with Nexon's rate limit.** Nexon answers requests from GitHub's servers much more
slowly than from a home connection (often 10–20 s per request once it starts refusing). The job therefore:

- searches each leaderboard starting from **last week's counts** — about 11 requests per class instead of ~45
  (about 21 the very first week, when there is nothing to start from);
- slows down by itself when Nexon refuses requests (up to 6 s between requests), and speeds up again after 25 clean ones;
- works in **passes of at most 90 minutes**, saving each class as soon as it is counted. Demographics are filed
  under the week's Thursday, and **catch-up passes** (Thursday 06:23, 12:23, 18:23, Friday 06:23, 18:23 UTC)
  resume where the previous one stopped. A pass that finds the week complete stops after a few seconds and
  commits nothing.

Each run's summary page shows a table (classes stored, refused, left, requests, seconds per request), and
an annotation explains a yellow (incomplete, the next pass resumes) or red (blocked or no progress) run.

### Day-to-day

| Task | How |
|---|---|
| Enter the weekly **Culvert score** | on the dashboard: type it in the Culvert card → **Record on GitHub** opens a pre-filled form → click **Create**. The *Culvert entry* workflow records it, refreshes the site (about a minute), replies and closes the issue. Or *Actions → Weekly entry → Run workflow* |
| Track a **new character** | *Actions → Add a character → Run workflow* — the name is checked against the rankings first |
| Leave a character out of the **Culvert** views | add its name to `config/culvertignore.txt` (one per line, `#` for comments). Its scores stay in the database but disappear from the tiles, totals, records, charts and exports at the next run (*Actions → Daily snapshot → Run workflow* to see it at once) |
| Stop tracking a character | remove its line from `config/characters.json` |

## Troubleshooting

**The Actions tab shows no workflow.** GitHub only reads workflows from `.github/workflows/` at the root of the
repository. Folders starting with a dot are *hidden* on Windows and macOS, so they are silently skipped when
you drag files onto the GitHub upload page. Show hidden files (Windows Explorer: *View → Show → Hidden items*;
macOS Finder: `Cmd + Shift + .`) and upload the `.github` folder, or create/edit each file on GitHub
(*Add file → Create new file*, typing the full path such as `.github/workflows/daily.yml`).
`git push` or GitHub Desktop avoid the problem entirely.

**HTTP 403 from Nexon / a red "Weekly GMS insights" run.** The ranking API has a firewall that blocks bursts.
The collector stays at ~1 call per second, slows down further on refusal and stops after 3 refused
leaderboards in a row (the run then shows red, but everything collected so far is committed). The catch-up
passes retry automatically; you can also *Run workflow* by hand later in the week.

**A weekly run hits the time limit.** It should not any more: each pass stops cleanly after 90 minutes. The
summary table of the run shows how many seconds each request took; above ~10 s, Nexon is throttling GitHub.

## Database

| Table / view | Grain | Content |
|---|---|---|
| `characters` | 1 / character | region, world, class, avatar, first/last snapshot |
| `snapshots` | 1 / character / day | every collected metric (key: character + date) |
| `rank_neighbors` | 1 / character / board / rank / day | the 2 characters above and below on each leaderboard |
| `weekly_manual` | 1 / character / week | Culvert score, note (week = Thursday to Wednesday, like the GMS weekly reset) |
| `class_peers` | 1 / peer / day | the ~100 class-leaderboard neighbours of each character |
| `demographics` | 1 / class or world / week | ranked characters and Lv 260/270/280/285/290/295/300 counts |
| `roster` | 1 / Lv 290+ character / week | name, class, level, lifetime EXP (week = its Thursday) |
| `roster_runs` | 1 / world / week | the list is complete: expected count, stored count, day it was read |
| `v_progress` | 1 / character / day | + `level_decimal`, `exp_gained`, `exp_per_day` (`LAG` window functions) |
| `v_peer_gains` | 1 / peer / day | peers' EXP gained between two captures |
| `v_latest`, `v_level_ups` | — | latest snapshot, first day of each level |

Lifetime EXP (`total_exp` = EXP needed to reach the level + EXP inside the level) keeps the daily gain exact
across level-ups and lets the demographics search work on a smooth quantity. Older databases are migrated
automatically when the tracker opens them.

## Sources & limits

- **API**: `https://www.nexon.com/api/maplestory/ranking/v1/no-auth/{eu|na}/{overall|world|job|legion|achievement|fame}` —
  undocumented, no key, used by the official rankings page (checked 7 Dec 2026). `page_index` is a *start rank*
  (10 rows per call). On the `job` board, `reboot_index=1` / `2` restricts to Heroic / Interactive worlds —
  in EU that is exactly Solis / Luna. The API may change without notice: `tests/` (real API payloads as fixtures) help diagnose.
- A character absent from the rankings (too low, renamed, banned) cannot be tracked.
- **EXP table**: whackybeanz.com (KMS table; the GMS difference is negligible).

## Security

- **No secret in the repository.** The workflows only use the built-in `GITHUB_TOKEN` (write access to this
  repository's contents, plus issues for the Culvert form). The personal access token used by cron-job.org
  lives only in cron-job.org (fine-grained, this repository only, *Actions* read/write).
- **Discord webhook** (optional): kept as an encrypted Actions secret, given only to the step that sends the messages,
  checked to be a Discord address, and left out of every log and error. Messages cannot ping anyone.
  The characters' pictures are only downloaded from `nexon.net`, checked and redrawn before being posted.
- **Untrusted input never reaches a shell.** Workflow inputs and issue forms are passed as environment
  variables, never pasted into a script; the tracker keeps them to one short line, checks character names
  (letters and digits, 2–13) and Culvert scores (0 – 10,000,000).
- **Exact dependency versions** (`requirements.txt`, sub-dependencies included): a workflow never installs a release
  published the night before. To update them, change the versions, run the tests, and check them with `pip-audit`.
- **Data integrity**: runs wait in line instead of cancelling each other; a leaderboard that does not answer never
  overwrites a known value; a weekly list cut short or read while Nexon was refreshing is thrown away and read again.
- **Culvert issues are processed only when opened by the repository owner**; anyone else's issue is ignored.
- **Website**: a Content-Security-Policy allows only this site, the chart library, Google Fonts and Nexon's avatar
  host; the chart library is pinned and integrity-checked (SRI); every name shown is HTML-escaped and avatar
  URLs are published only for Nexon hosts.
- **Everything here is public**: the database holds names, levels and ranks already shown on Nexon's public leaderboards
  (your characters, their neighbours, the weekly Lv 290+ list) and your Culvert scores. Do not put anything
  private in the *note* field.

## License & attribution

**© 2026 Tony WENG. All rights reserved.** This repository is public so the dashboard can be viewed and the
code read as part of a portfolio. It is **not** open source: copying, modifying, redistributing, republishing
or presenting this work (code, design, texts, analyses) as your own is not permitted without prior written
permission. See [LICENSE](LICENSE) for the full terms. Questions or reuse requests: open an issue on this repository.

MapleStory is a trademark of NEXON Korea Corporation / NEXON America Inc. Game data and character images
belong to NEXON and are shown for non-commercial, informational purposes. This is an unofficial fan project,
not affiliated with or endorsed by NEXON.
