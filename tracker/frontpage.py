# Maple Tracker — © 2026 Tony WENG. All rights reserved. Unauthorized copying or reuse is prohibited (see LICENSE).
"""Pictures of the Discord newspaper: the front page and the characters' portraits (Pillow, fonts in tracker/fonts)."""

from __future__ import annotations

import io
import logging
import re
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont

log = logging.getLogger("tracker")
ROOT = Path(__file__).resolve().parent.parent
FONTS = Path(__file__).resolve().parent / "fonts"
ICON = ROOT / "docs" / "assets" / "apple-touch-icon.png"
W, H, M = 1440, 800, 44                                          # drawn at twice the size Discord shows it
PAPER, INK, MUTED, HAIR = "#f8efdc", "#2a211a", "#65584a", "#cbbda3"
SPRITE_RE = re.compile(r"\Ahttps://[\w-]+(?:\.[\w-]+)*\.nexon\.net/[\w/.%=-]+\Z")
SPRITE_MAX_BYTES, SPRITE_MAX_SIDE = 2_000_000, 1000


def _font(name: str, size: int):
    return ImageFont.truetype(str(FONTS / name), size)


def serif(size):
    return _font("Lora-Bold.ttf", size)


def body(size):
    return _font("Lora-Regular.ttf", size)


def sans(size):
    return _font("InstrumentSans-Bold.ttf", size)


def wrap(draw, text: str, font, width: int, lines: int) -> list[str]:
    """Text cut into at most `lines` lines; the last one ends with … when something is left out."""
    out, words = [""], text.split()
    for i, w in enumerate(words):
        trial = f"{out[-1]} {w}".strip()
        if draw.textlength(trial, font=font) <= width or not out[-1]:
            out[-1] = trial
        elif len(out) < lines:
            out.append(w)
        else:
            out[-1] += "…"
            break
    for i, line in enumerate(out):                               # a single word wider than the column
        while draw.textlength(out[i], font=font) > width and len(out[i]) > 2:
            out[i] = out[i].rstrip("…")[:-1] + "…"
    return out


def fetch_sprite(url: str | None, session=None) -> Image.Image | None:
    """The character's picture, from Nexon's servers only; None when it cannot be had (the paper comes out anyway)."""
    if not url or not SPRITE_RE.match(url):
        return None
    try:
        r = (session or requests).get(url, timeout=15, allow_redirects=False)
        if r.status_code != 200 or not r.content or len(r.content) > SPRITE_MAX_BYTES:
            log.warning("Sprite not available (HTTP %s)", r.status_code)
            return None
        im = Image.open(io.BytesIO(r.content), formats=["PNG", "GIF", "WEBP"])
        if max(im.size) > SPRITE_MAX_SIDE:
            return None
        im = im.convert("RGBA")
        box = im.getchannel("A").getbbox()
        return im.crop(box) if box else None
    except Exception as exc:                                     # network, or a file that is not a picture
        log.warning("Sprite not available (%s)", type(exc).__name__)
        return None


def portrait(sprite: Image.Image | None, color: str, side: int, back: str) -> Image.Image:
    """Rounded square in the character's colour, with its picture (or a plain figure) in the middle."""
    tint = Image.blend(Image.new("RGB", (1, 1), back), Image.new("RGB", (1, 1), color), .22).getpixel((0, 0))
    im = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, side - 1, side - 1), side // 8, fill=tint)
    if sprite is None:
        d.ellipse((side * .3, side * .16, side * .7, side * .56), fill=color)
        d.pieslice((side * .2, side * .6, side * .8, side * 1.24), 180, 360, fill=color)
        return im
    room = side * .88
    scale = min(room / sprite.width, room / sprite.height)
    if scale >= 1:                                               # pixel art: whole factors keep it sharp
        scale = int(scale)
    size = (max(1, round(sprite.width * scale)), max(1, round(sprite.height * scale)))
    s = sprite.resize(size, Image.Resampling.NEAREST if scale >= 1 else Image.Resampling.LANCZOS)
    im.alpha_composite(s, ((side - size[0]) // 2, (side - size[1]) // 2))
    return im


def png(im: Image.Image) -> bytes:
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def _dark(color: str) -> tuple:
    return Image.blend(Image.new("RGB", (1, 1), color), Image.new("RGB", (1, 1), "#000000"), .3).getpixel((0, 0))


def _chart(d, x: int, y: int, w: int, h: int, days: list[dict], people: list[tuple[str, str]]):
    """Stacked bars, one per day: {"label", "values" (one per character, or None: no data)}."""
    top = max((sum(v or 0 for v in day["values"]) for day in days if day["values"]), default=0) or 1
    step, small = w / len(days), sans(25)
    base = y + h - 36
    for i, day in enumerate(days):
        cx, level = x + step * (i + .5), base
        d.text((cx, base + 8), day["label"], font=small, fill=MUTED, anchor="ma")
        if day["values"] is not None:
            for v, (_, color) in zip(day["values"], people):
                px = (v or 0) / top * (h - 76)
                if px >= 1:
                    d.rectangle((cx - step * .34, level - px, cx + step * .34, level), fill=color)
                    level -= px
        d.text((cx, level - 6), day["total"], font=small, fill=INK if day["values"] else MUTED, anchor="ms")
    d.line((x, base, x + w, base), fill=HAIR, width=2)


def render(page: dict, sprite: Image.Image | None) -> Image.Image:
    """`page`: title, left, middle, right, kicker, headline, text, accent, hero_color, chart_title, days, people, numbers."""
    im = Image.new("RGB", (W, H), PAPER)
    d = ImageDraw.Draw(im)
    f = sans(27)
    d.text((M, 34), page["left"], font=f, fill=MUTED)
    d.text((W / 2, 34), page["middle"], font=f, fill=MUTED, anchor="ma")
    d.text((W - M, 34), page["right"], font=f, fill=MUTED, anchor="ra")
    # Masthead
    big, icon = serif(112), Image.open(ICON).convert("RGB").resize((96, 96), Image.Resampling.LANCZOS)
    mask = Image.new("L", (384, 384), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, 383, 383), 84, fill=255)
    tw = d.textlength(page["title"], font=big)
    x0 = int((W - tw - 124) / 2)
    im.paste(icon, (x0, 94), mask.resize((96, 96), Image.Resampling.LANCZOS))
    d.text((x0 + 124, 142), page["title"], font=big, fill=INK, anchor="lm")
    d.rectangle((M, 222, W - M, 229), fill=INK)
    d.rectangle((M, 236, W - M, 237), fill=INK)
    # Lead article, portrait, chart
    accent, left_w = _dark(page["accent"]), 520
    head = serif(60)
    lines = wrap(d, page["headline"], head, left_w, 3)
    text = wrap(d, page["text"], body(31), left_w, 4 if len(lines) < 3 else 2)
    tall = 38 + len(lines) * 68 + 14 + len(text) * 42
    y = 254 + max(0, (390 - tall) // 2)
    d.text((M, y), page["kicker"], font=sans(28), fill=accent)
    y += 38
    for line in lines:
        d.text((M, y), line, font=head, fill=INK)
        y += 68
    y += 14
    for line in text:
        d.text((M, y), line, font=body(31), fill=INK)
        y += 42
    p = portrait(sprite, page["hero_color"], 270, PAPER)
    im.paste(p, (M + left_w + 28, 316), p)
    cx, cw = 902, W - M - 902
    d.text((cx, 262), page["chart_title"], font=sans(28), fill=accent)
    _chart(d, cx, 304, cw, 262, page["days"], page["people"])
    for i, (name, color) in enumerate(page["people"][:4]):       # legend, two by two
        lx, ly = cx + (i % 2) * (cw // 2), 582 + (i // 2) * 34
        d.rectangle((lx, ly + 5, lx + 18, ly + 23), fill=color)
        d.text((lx + 28, ly), wrap(d, name, sans(25), cw // 2 - 36, 1)[0], font=sans(25), fill=MUTED)
    # Key figures
    d.rectangle((M, 662, W - M, 663), fill=INK)
    n = len(page["numbers"])
    for i, (value, label) in enumerate(page["numbers"]):
        col = (W - 2 * M) / n
        mid = M + col * (i + .5)
        if i:
            d.line((M + col * i, 664, M + col * i, 772), fill=HAIR, width=2)
        size = 52
        while size > 28 and d.textlength(value, font=serif(size)) > col - 24:
            size -= 4
        d.text((mid, 708), value, font=serif(size), fill=INK, anchor="mm")
        d.text((mid, 740), label, font=sans(25), fill=MUTED, anchor="ma")
    return im
