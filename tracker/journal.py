# Maple Tracker — © 2026 Tony WENG. All rights reserved. Unauthorized copying or reuse is prohibited (see LICENSE).
"""Contents of the Discord newspaper: The Maple Daily (one day) and The Maple Weekly (one GMS week).

An edition is {"page": what the front page shows, "hero": index of the character on it (or None), "alt": description of
the picture, "embeds": the articles}. An embed about a character carries "who", its index, for its portrait.
"""

from __future__ import annotations

import os
import re
from datetime import date, timedelta

ORANGE, GOLD, SKY, GREY, VIOLET, RED = "#f97316", "#eab308", "#0ea5e9", "#64748b", "#8b5cf6", "#e5484d"
PALETTE = [("#f97316", "🟧"), ("#e11d48", "🟥"), ("#2563eb", "🟦"), ("#8b5cf6", "🟪"),
           ("#16a34a", "🟩"), ("#ca8a04", "🟨"), ("#92400e", "🟫"), ("#6b7280", "⬜")]
MAX_CHARS = len(PALETTE)
FIRST_WEEK = date(2026, 12, 3)
MIN_MOVERS = 20              # players needed to tell a day without Nexon update from a quiet one


# ---------------------------------------------------------------- formatting
UNITS = ((1e15, "Q"), (1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K"))


def big(n, digits=2) -> str:
    if n is None:
        return "—"
    for div, unit in UNITS:
        if abs(n) >= div:
            return f"{n / div:.{digits}f} {unit}"
    return f"{n:.0f}"


def md(text) -> str:
    """Text from the game shown as is: no Discord formatting, link or mention."""
    return re.sub(r"([\\*_~`|>\[\]()#@:<-])", r"\\\1", str(text or ""))


def day(d: str, year=False, weekday=False) -> str:
    x = date.fromisoformat(d)
    return f"{x:%A} " * weekday + f"{x.day} {x:%B}" + f" {x.year}" * year


def plus(d: str, n: int) -> str:
    return (date.fromisoformat(d) + timedelta(days=n)).isoformat()


def gap(a: str, b: str) -> int:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def versus(now, before) -> str | None:
    """×3.3, +12%, −8%, or None when there is nothing to compare with."""
    if now is None or not before:
        return None
    if now >= 2 * before:
        return f"×{now / before:.1f}" if now < 100 * before else "×100+"
    p = round((now / before - 1) * 100)
    return "=" if p == 0 else f"{'+' if p > 0 else '−'}{abs(p)}%"


def move(now, before) -> str:
    """Places won or lost in a ranking (Discord has no coloured text: the picture says it)."""
    if not now or not before or now == before:
        return ""
    return f" 📈 +{before - now}" if now < before else f" 📉 −{now - before}"


def bar(pct, square: str) -> str:
    n = 10 if pct is None else min(10, int(pct // 10))
    return square * n + "⬛" * (10 - n)


def some(names: list[str], limit=5) -> str:
    return ", ".join(f"**{md(n)}**" for n in names[:limit]) + (f" and {len(names) - limit} more" if len(names) > limit else "")


def count(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def site(query: str = "") -> str | None:
    owner, _, repo = os.environ.get("GITHUB_REPOSITORY", "").partition("/")
    return f"https://{owner.lower()}.github.io/{repo}/{query}" if repo else None


def embed(title: str, color: str, text: str, url: str | None = None, **more) -> dict:
    e = {"title": title[:256], "color": int(color[1:], 16), "description": text[:2000], **more}
    return {**e, "url": url} if url else e


# ---------------------------------------------------------------- facts
def at(c: dict, d: str) -> dict | None:
    """Last snapshot on or before day d."""
    return next((h for h in reversed(c["history"]) if h["d"] <= d), None)


def on(c: dict, d: str) -> dict | None:
    return next((h for h in c["history"] if h["d"] == d), None)


def updated(peers, d: str) -> bool | None:
    """Did Nexon refresh its rankings that day? Yes as soon as one class neighbour earned EXP since the capture
    before; None when too few players can be compared."""
    dates = [x for x in peers.snapshot_date.unique() if x < d]
    if not dates or not (peers.snapshot_date == d).any():
        return None
    a, b = (peers[peers.snapshot_date == x].set_index(["region", "job", "name"]).total_exp for x in (max(dates), d))
    both = a.index.intersection(b.index)
    return bool((a[both] != b[both]).any()) if len(both) >= MIN_MOVERS else None


def crossings(char: dict, peers, d: str) -> dict[str, list[str]]:
    """Players of the character's class and world it overtook, or who overtook it, between day d and the capture
    before: the sign of the EXP gap changed."""
    none = {"passed": [], "passed_by": []}
    mine = {h["d"]: h["total"] for h in char["history"]}
    world = char["latest"].get("world_id")
    p = peers[(peers.job == char["job"]) & (peers.region == char["region"]) & (peers.snapshot_date <= d)
              & (peers.name.str.lower() != char["name"].lower())]
    if world is not None:
        p = p[p.world_id == int(world)]
    dates = [x for x in sorted(p.snapshot_date.unique()) if x in mine][-2:]
    if len(dates) < 2 or dates[1] != d or gap(*dates) > 3:
        return none
    a, b = (p[p.snapshot_date == x].set_index("name").total_exp.astype("int64").to_dict() for x in dates)
    gaps = [(n, a[n] - mine[dates[0]], b[n] - mine[dates[1]]) for n in a if n in b]
    return {"passed": [n for n, x, y in sorted(gaps, key=lambda g: -g[2]) if x > 0 > y],
            "passed_by": [n for n, x, y in sorted(gaps, key=lambda g: g[2]) if x < 0 < y]}


def _chart_days(chars, peers, first: str, n: int, last: str) -> list[dict]:
    out = []
    for i in range(n):
        d = plus(first, i)
        snaps = [on(c, d) for c in chars]
        known = d <= last and any(snaps) and updated(peers, d) is not False
        values = [(h or {}).get("gained") or 0 for h in snaps] if known else None
        out.append({"label": f"{date.fromisoformat(d):%a}", "values": values, "total": big(sum(values), 0) if known else "—"})
    return out


def _page(title, left, right, chars, **more) -> dict:
    regions = sorted({c["region"].upper() for c in chars})
    worlds = sorted({c["world_name"] for c in chars if c["world_name"]})
    return {"title": title, "left": left, "right": right,
            "middle": " · ".join(["MapleStory", "GMS " + "/".join(regions), "/".join(worlds)]).rstrip(" ·"),
            "people": [(c["name"], PALETTE[i][0]) for i, c in enumerate(chars)], **more}


def _edition(page: dict, hero: int | None, embeds: list[dict]) -> dict:
    page["hero_color"] = PALETTE[hero][0] if hero is not None else "#94a3b8"
    alt = f"{page['title']}, {page['right']}. {page['headline']}. {page['text']} " \
          + ", ".join(f"{label}: {value}" for value, label in page["numbers"])
    return {"page": page, "hero": hero, "alt": alt[:1000], "embeds": embeds}


def _card(i: int, c: dict, now: dict, first: str, extra: str = "") -> dict:
    color, square = PALETTE[i]
    pct = now.get("pct")
    return embed(f"{md(c['name'])} · {md(c['job'])}", color, f"{first}\n{bar(pct, square)}\n{extra}",
                 url=site(f"?view=characters&c={c['name']}"), who=i)


def _rank(c, now, before) -> str:
    r = now.get("r_job_world")
    return f"🏅 **#{r}** {md(c['job'])} in {md(c['world_name'] or 'its world')}{move(r, (before or {}).get('r_job_world'))}" if r else ""


# ---------------------------------------------------------------- The Maple Daily
def daily(dash: dict, peers, d: str) -> dict:
    chars = dash["characters"][:MAX_CHARS]
    here = [(i, c, on(c, d)) for i, c in enumerate(chars) if on(c, d)]
    if not here:
        return {"page": None, "hero": None, "alt": "", "embeds": [embed(
            f"⚠️ No edition for {day(d, weekday=True)}", RED,
            "The tracker recorded nothing that day: check the *Daily snapshot* runs in the Actions tab.")]}
    start = min(c["history"][0]["d"] for c in chars if c["history"])
    seen = sorted({h["d"] for c in chars for h in c["history"]})
    captured = [x for x in seen if x < d]
    # The day the EXP is counted from: the last one with data from Nexon
    base = next((x for x in reversed(captured) if updated(peers, x) is not False), captured[-1] if captured else None)
    span = gap(base, d) if base else 1
    gains = {i: h["total"] - at(c, base)["total"] if base and at(c, base) else None for i, c, h in here}
    total = sum(v or 0 for v in gains.values())
    ups = [(i, c, u["level"]) for i, c, _ in here for u in c["level_ups"] if (base or "") < u["date"] <= d]
    rivals = [(i, c, h, crossings(c, peers, d)) for i, c, h in here]
    wins = [(i, c, h, x["passed"]) for i, c, h, x in rivals if x["passed"]]
    losses = [(i, c, h, x["passed_by"]) for i, c, h, x in rivals if x["passed_by"]]
    n_moves = sum(len(x[3]) for x in wins + losses)
    common = dict(chart_title="EXP, last 7 days", days=_chart_days(chars, peers, plus(d, -6), 7, d), accent=ORANGE)
    make = lambda **k: _page("The Maple Daily", f"No. {gap(start, d) + 1}", day(d, year=True, weekday=True), chars, **{**common, **k})  # noqa: E731

    if updated(peers, d) is False:
        return _edition(make(kicker="Stop press", headline="No news from Nexon", accent=GREY,
                             text="The rankings were not updated yesterday, for anyone. The missing EXP will be in the next "
                                  "edition, marked as covering several days.",
                             numbers=[("0", "EXP published"), (str(len(here)), "snapshots recorded"), ("0", "level-ups"),
                                      ("0", "rival moves")]), None, [])

    # Totals of the days before, for the comparison and the record
    totals = {}
    for x in captured:
        got = [on(c, x)["gained"] for c in chars if on(c, x) and on(c, x)["gained"] is not None]
        if got and updated(peers, x) is not False:
            totals[x] = sum(got)
    star = max((i for i, v in gains.items()), key=lambda i: gains[i] or 0)
    record = span == 1 and len(totals) >= 7 and total > max(totals.values())
    of = lambda i, h: f"now #{h['r_job_world']} in {chars[i]['world_name']}" if h.get("r_job_world") else "climbing"  # noqa: E731
    if ups:
        hero, c, lvl = max(ups, key=lambda u: u[2])
        earlier = [u["date"] for u in c["level_ups"] if u["date"] <= (base or d)]
        page = make(kicker="Front page", headline=f"{c['name']} reaches level {lvl}!",
                    text=f"The {c['job']} levels up" + (f" for the first time since {day(earlier[-1])}" if earlier else "")
                         + f", with +{big(gains[hero])} EXP" + (f" in {span} days." if span > 1 else " in one day."))
    elif wins:
        hero, c, h, names = max(wins, key=lambda w: len(w[3]))
        page = make(kicker="Rivals", headline=f"{c['name']} overtakes {names[0] if len(names) == 1 else count(len(names), 'rival')}",
                    text=f"The {c['job']} is {of(hero, h)}, thanks to +{big(gains[hero])} EXP.")
    elif record:
        hero = star
        page = make(kicker="Record", headline="Best day on record",
                    text=f"{big(total)} EXP in one day: nothing like it since tracking began on {day(start)}. "
                         f"{chars[star]['name']} earned most of it.")
    elif total == 0:
        hero = None
        page = make(kicker="Day off", headline="A quiet day in Maple World", accent=GREY,
                    text="No EXP recorded yesterday for any of your characters. Even heroes need a rest.")
    elif losses:
        hero, c, h, names = max(losses, key=lambda w: len(w[3]))
        page = make(kicker="Rivals", headline=f"{names[0] if len(names) == 1 else count(len(names), 'rival')} "
                                              f"{'overtakes' if len(names) == 1 else 'overtake'} {c['name']}",
                    text=f"The {c['job']} is {of(hero, h).replace('climbing', 'losing ground')}. {chars[star]['name']} leads the day "
                         f"with +{big(gains[star])} EXP.")
    else:
        hero = star
        page = make(kicker="Front page", headline=f"{chars[star]['name']} leads the day",
                    text=f"+{big(gains[star])} EXP for the {chars[star]['job']}, {round((gains[star] or 0) / total * 100)}% of the account's total.")
    if span > 1:
        second = (big(total / span), "EXP per day")
    else:
        before = totals.get(base)
        vs = versus(total, before) if total else None
        second = (vs, "vs the day before") if vs else (big(before), "the day before")
    page["numbers"] = [(big(total) if total else "0", "EXP yesterday" if span == 1 else f"EXP in {span} days"), second,
                       (str(len(ups)), "level-up" if len(ups) == 1 else "level-ups"),
                       (str(n_moves), "rival move" if n_moves == 1 else "rival moves")]

    news = [f"⬆️ **{md(c['name'])}** reached **level {lvl}**" for _, c, lvl in ups]
    news += [f"⚔️ **{md(c['name'])}** overtook {some(x)} in the {md(c['world_scope'])} {md(c['job'])} ranking" for _, c, _, x in wins]
    news += [f"🛡️ **{md(c['name'])}** was overtaken by {some(x)} in the {md(c['world_scope'])} {md(c['job'])} ranking"
             for _, c, _, x in losses]
    if total:
        news.append(f"🏆 Star of the day: **{md(chars[star]['name'])}**, {round((gains[star] or 0) / total * 100)}% of the EXP")
    if record:
        news.append("🔥 Best day since tracking began")
    if span > 1:
        news.append(f"🗓️ This edition covers {span} days (since {day(base)})")
    absent = [c["name"] for c in chars if not on(c, d)]
    if absent:
        news.append(f"⚠️ No snapshot for {some(absent)}")
    embeds = [embed("📰 Headlines", GOLD, "\n".join(news))] if news else []

    for i, c, h in here:
        before = at(c, base) if base else None
        up = before and h["lvl"] > before["lvl"]
        pct = f" · {h['pct']:.2f}%" if h.get("pct") is not None else ""
        first = f"⬆️ **LEVEL UP!** Lv {before['lvl']} → **Lv {h['lvl']}**{pct}" if up else f"Lv **{h['lvl']}**{pct}"
        g = gains[i]
        exp = "✨ first snapshot" if g is None else f"✨ **+{big(g)}** EXP" if g else "💤 no EXP"
        embeds.append(_card(i, c, h, first, "  ".join(x for x in (exp, _rank(c, h, before)) if x)))

    soon = []
    for i, c, h in here:
        nxt = c["eta"]["next_level"]
        if nxt.get("date") and gap(d, nxt["date"]) <= 60 and c["history"][-1]["d"] == d:
            soon.append((nxt["date"], f"{PALETTE[i][1]} **{md(c['name'])}**: Lv {nxt['target']} {_around(nxt['date'], d)}"))
    duels = sorted((x["date"], c["name"], x["name"]) for _, c, _ in here for x in (c.get("rivals") or {}).get("above", [])
                   if x.get("date") and gap(d, x["date"]) <= 60)
    lines = [t for _, t in sorted(soon)[:3]]
    if duels:
        lines.append(f"⚔️ Next duel: **{md(duels[0][1])}** could pass **{md(duels[0][2])}** {_around(duels[0][0], d)}")
    if site():
        lines.append(f"[Open the dashboard ›]({site()})")
    if lines:
        embeds.append(embed("🔭 Coming up", SKY, "\n".join(lines)))
    return _edition(page, hero, embeds)


def _around(when: str, d: str) -> str:
    return "**any day now**" if gap(d, when) <= 1 else f"around **{day(when, year=when[:4] != d[:4])}**"


# ---------------------------------------------------------------- The Maple Weekly
def weekly(dash: dict, peers, ws: str) -> dict | None:
    """The GMS week starting on Thursday `ws`, from snapshot to snapshot (same rules as the Recap tab)."""
    chars = dash["characters"][:MAX_CHARS]
    we, eve, eve2 = plus(ws, 6), plus(ws, -1), plus(ws, -8)
    rows = []
    for i, c in enumerate(chars):
        inside = [h for h in c["history"] if ws <= h["d"] <= we]
        if not inside:
            continue
        first, last, older = at(c, eve) or inside[0], inside[-1], at(c, eve2)
        by_week = {w["week_start"]: w["culvert"] for w in c["weekly"] if w["culvert"] is not None}
        rows.append({"i": i, "c": c, "first": first, "last": last, "exp": last["total"] - first["total"],
                     "before": first["total"] - older["total"] if older and first["d"] < ws else None,
                     "culvert": by_week.get(ws), "culvert_before": by_week.get(plus(ws, -7)),
                     "best": max(((h["gained"], h["d"]) for h in inside if h["d"] > first["d"] and h["gained"]), default=None)})
    if not rows:
        return None
    total = sum(r["exp"] for r in rows)
    before = sum(r["before"] for r in rows) if all(r["before"] is not None for r in rows) else None
    gained = sum(r["last"]["lvl"] - r["first"]["lvl"] for r in rows)
    raiders = [r for r in rows if not r["c"].get("culvert_ignored")]
    scores = [r["culvert"] for r in raiders if r["culvert"] is not None]
    star = max(rows, key=lambda r: r["exp"])
    climber = [r for r in rows if r["last"]["lvl"] > r["first"]["lvl"]]
    hero = max(climber, key=lambda r: r["last"]["lvl"]) if climber else star
    name, job, now, was = hero["c"]["name"], hero["c"]["job"], hero["last"].get("r_job_world"), hero["first"].get("r_job_world")
    text = f"+{big(hero['exp'])} EXP for the {job}"
    if now:
        text += f", who climbs to #{now} in {hero['c']['world_name']}" if was and now < was else f", #{now} in {hero['c']['world_name']}"
    vs = versus(total, before)
    text += "." + (f" Account total: {vs} on the week before." if vs and vs != "=" else "")
    span = f"{date.fromisoformat(ws).day}" + ("" if ws[:7] == we[:7] else f" {date.fromisoformat(ws):%B}")
    numbers = [(big(total) if total else "0", "EXP this week")]
    if raiders:
        numbers += [(f"{sum(scores):,}" if scores else "—", "Culvert total"), (f"{len(scores)} of {len(raiders)}", "scores entered")]
    numbers.append((str(gained), "level gained" if gained == 1 else "levels gained"))
    page = _page("The Maple Weekly", f"Week {gap(FIRST_WEEK.isoformat(), ws) // 7 + 1}", f"{span} – {day(we, year=True)}", chars,
                 kicker="The week in review", accent=VIOLET, text=text if total else "No EXP recorded this week.",
                 headline=f"{name} reaches level {hero['last']['lvl']}!" if climber else
                 f"{name} carries the week" if total else "A quiet week in Maple World",
                 chart_title="EXP per day", days=_chart_days(chars, peers, ws, 7, we), numbers=numbers)
    embeds = []
    for r in rows:
        a, b = r["first"], r["last"]
        pct = lambda h: f"{h['pct']:.1f}%" if h.get("pct") is not None else "max"      # noqa: E731
        first = f"⬆️ Lv {a['lvl']} → **Lv {b['lvl']}** · {pct(b)}" if b["lvl"] > a["lvl"] else f"Lv **{b['lvl']}** · {pct(a)} → **{pct(b)}**"
        vs = versus(r["exp"], r["before"])
        exp = (f"✨ **+{big(r['exp'])}** EXP" + (f" ({vs})" if vs and vs != "=" else "")) if r["exp"] else "💤 no EXP"
        lines = ["  ".join(x for x in (exp, _rank(r["c"], b, a)) if x)]
        if r in raiders:
            cv = versus(r["culvert"], r["culvert_before"])
            lines.append("🏰 Culvert " + ("not entered" if r["culvert"] is None
                                          else f"**{r['culvert']:,}**" + (f" ({cv})" if cv and cv != "=" else "")))
        if r["best"]:
            lines.append(f"🔥 Best day: {big(r['best'][0])} on {day(r['best'][1], weekday=True)}")
        embeds.append(_card(r["i"], r["c"], b, first, "\n".join(lines)))
    if site():
        embeds.append(embed("📖 Full recap", VIOLET, f"[Open the weekly recap ›]({site(f'?view=recap&w={ws}')})"))
    return _edition(page, hero["i"] if total else None, embeds)
