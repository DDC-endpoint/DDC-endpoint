"""Generate the themed SVGs used by the profile README.

Mirrors damiandc.com: ivory / ink-navy / electric-blue palette, Instrument Serif
display type, Manrope body, JetBrains Mono labels. Every SVG is written twice
(light + dark) and embeds only the glyphs it uses, so GitHub renders the real
fonts even though READMEs cannot load CSS or web fonts.

Run:  pip install fonttools brotli pillow
      python scripts/build.py              # every block (+ activity if GITHUB_TOKEN is set)
      python scripts/build.py --activity   # only the contribution calendar (daily workflow)
"""

from __future__ import annotations

import base64
import datetime as dt
import io
import json
import os
import re
import sys
import urllib.request
from pathlib import Path
from xml.sax.saxutils import escape

from fontTools import subset
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parent.parent
FONTS = ROOT / "scripts" / "fonts"
SRC = ROOT / "scripts" / "src"
OUT = ROOT / "assets"

W = 900  # common viewBox width so every block scales identically on GitHub

# --------------------------------------------------------------------------
# Design tokens (taken from damiandc.com's CSS custom properties)
# --------------------------------------------------------------------------
THEMES = {
    "light": dict(
        bg="#F6F6F1", panel="#FBFBF7", ink="#0B1F3A", soft="#16315A",
        faint="#5A6B82", electric="#2563EB", rule="#D9DEE6", mist="#EEF4FD",
        sky="#DBEAFE", live="#22C55E",
        # terminal keeps the site's dark "lab" look in both themes
        term_bg="#0B1F3A", term_bar="#112646", term_line="#2A3F63",
        term_text="#F6F6F1", term_dim="#8EA1C0", term_accent="#60A5FA",
    ),
    "dark": dict(
        bg="#0B1F3A", panel="#112646", ink="#F6F6F1", soft="#A2B4D0",
        faint="#8EA1C0", electric="#3B82F6", rule="#2A3F63", mist="#142C52",
        sky="#2D5496", live="#22C55E",
        term_bg="#0D2344", term_bar="#112646", term_line="#2A3F63",
        term_text="#F6F6F1", term_dim="#8EA1C0", term_accent="#60A5FA",
    ),
}

FONT_FILES = {
    "serif": "instrument-serif-latin-400-normal.woff2",
    "serif-i": "instrument-serif-latin-400-italic.woff2",
    "sans": "manrope-latin-400-normal.woff2",
    "sans-m": "manrope-latin-500-normal.woff2",
    "mono": "jetbrains-mono-latin-400-normal.woff2",
    "mono-m": "jetbrains-mono-latin-500-normal.woff2",
    "mono-b": "jetbrains-mono-latin-700-normal.woff2",
}
_font_cache: dict[str, TTFont] = {}


def font(key: str) -> TTFont:
    if key not in _font_cache:
        _font_cache[key] = TTFont(FONTS / FONT_FILES[key])
    return _font_cache[key]


def measure(text: str, key: str, size: float, tracking: float = 0) -> float:
    f = font(key)
    cmap, hmtx, upm = f.getBestCmap(), f["hmtx"], f["head"].unitsPerEm
    w = 0
    for ch in text:
        g = cmap.get(ord(ch)) or cmap.get(ord("?"))
        w += hmtx[g][0]
    return w * size / upm + tracking * len(text)


def wrap(text: str, key: str, size: float, width: float) -> list[str]:
    lines, cur = [], ""
    for word in text.split():
        test = f"{cur} {word}".strip()
        if cur and measure(test, key, size) > width:
            lines.append(cur)
            cur = word
        else:
            cur = test
    if cur:
        lines.append(cur)
    return lines


# --------------------------------------------------------------------------
# SVG builder that records which glyphs each font needs
# --------------------------------------------------------------------------
class Svg:
    def __init__(self, w: int, h: int, title: str):
        self.w, self.h, self.title = w, h, title
        self.parts: list[str] = []
        self.chars: dict[str, set[str]] = {}
        self.css: list[str] = []

    def add(self, s: str) -> None:
        self.parts.append(s)

    def use(self, key: str, text: str) -> None:
        self.chars.setdefault(key, set()).update(text)

    def text(self, x, y, s, key, size, fill, anchor="start", ls=0, extra=""):
        self.use(key, s)
        self.add(
            f'<text x="{x:g}" y="{y:g}" class="f-{key}" font-size="{size:g}" '
            f'fill="{fill}" text-anchor="{anchor}"'
            + (f' letter-spacing="{ls:g}"' if ls else "")
            + f"{extra}>{escape(s)}</text>"
        )

    def spans(self, x, y, runs, anchor="start", extra=""):
        """runs: list of (text, key, size, fill, letter_spacing)."""
        inner = []
        for s, key, size, fill, ls in runs:
            self.use(key, s)
            inner.append(
                f'<tspan class="f-{key}" font-size="{size:g}" fill="{fill}"'
                + (f' letter-spacing="{ls:g}"' if ls else "")
                + f">{escape(s)}</tspan>"
            )
        self.add(
            f'<text x="{x:g}" y="{y:g}" text-anchor="{anchor}"{extra}>'
            + "".join(inner) + "</text>"
        )

    def render(self) -> str:
        faces = []
        for key, chars in sorted(self.chars.items()):
            faces.append(
                f"@font-face{{font-family:'{key}';"
                f"src:url(data:font/woff2;base64,{subset_font(key, chars)}) format('woff2');}}"
                f".f-{key}{{font-family:'{key}',"
                + ("serif" if key.startswith("serif") else
                   "monospace" if key.startswith("mono") else "sans-serif")
                + ";}"
            )
        style = "".join(faces) + "".join(self.css)
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w}" height="{self.h}" '
            f'viewBox="0 0 {self.w} {self.h}" role="img" aria-label="{escape(self.title)}">'
            f"<title>{escape(self.title)}</title><style>{style}</style>"
            + "".join(self.parts) + "</svg>\n"
        )


def subset_font(key: str, chars: set[str]) -> str:
    opts = subset.Options()
    opts.flavor = "woff2"
    opts.layout_features = ["kern", "liga"]
    opts.name_IDs = []
    opts.notdef_outline = True
    f = TTFont(FONTS / FONT_FILES[key])
    sub = subset.Subsetter(opts)
    sub.populate(text="".join(chars) + " ")
    sub.subset(f)
    buf = io.BytesIO()
    f.flavor = "woff2"
    f.save(buf)
    return base64.b64encode(buf.getvalue()).decode()


def image_data(path: Path, w: int, h: int, q: int = 72) -> str:
    from PIL import Image  # only the static cards need Pillow

    im = Image.open(path).convert("RGB")
    if path.suffix == ".png":  # browser captures: drop the 15px scrollbar
        im = im.crop((0, 0, im.width - 15, im.height))
    # cover-crop to the target ratio, anchored top
    ratio = w / h
    iw, ih = im.size
    if iw / ih > ratio:
        nw = int(ih * ratio)
        im = im.crop(((iw - nw) // 2, 0, (iw - nw) // 2 + nw, ih))
    else:
        im = im.crop((0, 0, iw, int(iw / ratio)))
    im = im.resize((w, h), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=q, optimize=True, progressive=True)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def dots(svg: Svg, x: float, y: float, t: dict, r=4.5, gap=14) -> None:
    for i in range(3):
        svg.add(f'<circle cx="{x + i * gap:g}" cy="{y:g}" r="{r}" fill="{t["term_line"]}"/>')


# --------------------------------------------------------------------------
# Blocks
# --------------------------------------------------------------------------
def hero(t: dict) -> Svg:
    H = 456
    s = Svg(W, H, "Damian De Cruz — Creative Technologist · Freelance Web Designer")
    s.add(
        "<defs>"
        f'<radialGradient id="glow" cx="0.8" cy="0.75" r="0.6">'
        f'<stop offset="0" stop-color="{t["electric"]}" stop-opacity="0.16"/>'
        f'<stop offset="1" stop-color="{t["electric"]}" stop-opacity="0"/></radialGradient>'
        f'<clipPath id="card"><rect width="{W}" height="{H}" rx="14"/></clipPath>'
        "</defs>"
        f'<g clip-path="url(#card)"><rect width="{W}" height="{H}" fill="{t["bg"]}"/>'
        f'<rect width="{W}" height="{H}" fill="url(#glow)"/>'
    )
    # top bar
    s.spans(36, 38, [("DDC", "mono-b", 10.5, t["faint"], 2.2),
                     (" / DAMIAN DE CRUZ", "mono-b", 10.5, t["ink"], 2.2)])
    s.text(W - 36, 38, "AVAILABLE · 2026", "mono-b", 10.5, t["ink"], "end", 2.2)
    aw = measure("AVAILABLE · 2026", "mono-b", 10.5, 2.2)
    s.add(f'<circle cx="{W - 36 - aw - 10:.1f}" cy="34.5" r="3.2" fill="{t["electric"]}" class="pulse"/>')
    s.css.append("@keyframes p{0%,100%{opacity:1}50%{opacity:.35}}.pulse{animation:p 2s ease-in-out infinite}")
    s.add(f'<line x1="0" y1="60" x2="{W}" y2="60" stroke="{t["rule"]}"/>')

    # coordinates + index
    s.text(36, 94, "N 6.9271° / E 79.8612°", "mono", 10.5, t["faint"], ls=1.6)
    s.text(36, 112, "COLOMBO · SRI LANKA", "mono", 10.5, t["faint"], ls=1.6)
    s.text(W - 36, 94, "(001)", "mono", 10.5, t["faint"], "end", 1.6)
    s.text(W - 36, 112, "INDEX / GITHUB", "mono", 10.5, t["faint"], "end", 1.6)

    # name
    s.text(36, 168, "CREATIVE TECHNOLOGIST · FREELANCE WEB DESIGNER", "mono-m", 10.5, t["soft"], ls=2.2)
    s.text(30, 292, "DAMIAN", "serif", 138, t["ink"], ls=-4)
    s.spans(30, 412, [("DE", "serif-i", 138, t["electric"], -4),
                      (" CRUZ", "serif", 138, t["ink"], -4),
                      (".", "serif", 138, t["ink"], 0)])

    # intro, right column, bottom-aligned with the name's baseline
    intro = ("Second-year BSc (Hons) Computer Science at IIT, the University of "
             "Westminster's campus in Sri Lanka. Building things on the internet at "
             "the seam of code, design and curiosity.")
    lines = wrap(intro, "sans", 14.5, 300)
    x, base = 564, 412
    top = base - 22 * len(lines) - 30
    s.add(f'<line x1="{x}" y1="{top - 24}" x2="{W - 36}" y2="{top - 24}" stroke="{t["rule"]}"/>')
    s.text(x, top, "IN SHORT", "mono", 9.5, t["faint"], ls=1.8)
    for i, line in enumerate(lines):
        s.text(x, top + 30 + i * 22, line, "sans", 14.5, t["soft"])
    s.add("</g>")
    s.add(f'<rect x="0.5" y="0.5" width="{W - 1}" height="{H - 1}" rx="14" fill="none" stroke="{t["rule"]}"/>')
    return s


def header(t: dict, num: str, label: str, idx: str, headline=None) -> Svg:
    """Section label row, plus the site's serif headline with one italic blue word.

    headline: (before, italic word, after) or None for a label-only header.
    """
    H = 132 if headline else 54
    s = Svg(W, H, f"§ {num} — {label}" + (f": {''.join(headline)}" if headline else ""))
    s.text(2, 30, f"§ {num} — {label.upper()}", "mono-m", 11, t["faint"], ls=2.4)
    s.text(W - 2, 30, f"({idx})", "mono", 11, t["faint"], "end", 1.6)
    s.add(f'<line x1="0" y1="45" x2="{W}" y2="45" stroke="{t["rule"]}"/>')
    if headline:
        a, b, c = headline
        s.spans(-1, 108, [(a, "serif", 56, t["ink"], -1.2), (b, "serif-i", 56, t["electric"], -1.2),
                          (c, "serif", 56, t["ink"], 0)])
    return s


def about(t: dict) -> Svg:
    cols = [
        ("WHAT I BUILD", "Small, sharp", "websites.",
         "For businesses and creatives, plus my own tools and generative experiments."),
        ("HOW I WORK", "Obsessive about", "details.",
         "And fast. Most client sites go from brief to live in a couple of days."),
        ("RIGHT NOW", "Booking", "2026 projects.",
         "Trading as DDC Web Services, building ai-studio and studying CS at IIT."),
    ]
    H = 250
    s = Svg(W, H, "Notes on the maker")
    s.add(f'<rect x="0.5" y="0.5" width="{W - 1}" height="{H - 1}" rx="14" fill="{t["panel"]}" stroke="{t["rule"]}"/>')
    cw = (W - 72) / 3
    for i, (lab, a, b, body) in enumerate(cols):
        x = 36 + i * (cw + 0)
        if i:
            s.add(f'<line x1="{x - 14:.1f}" y1="36" x2="{x - 14:.1f}" y2="{H - 36}" stroke="{t["rule"]}"/>')
        s.text(x, 52, f"0{i + 1} — {lab}", "mono-m", 10, t["faint"], ls=2)
        s.spans(x, 98, [(a + " ", "serif", 30, t["ink"], -0.6)])
        s.spans(x, 130, [(b, "serif-i", 30, t["electric"], -0.6)])
        for j, line in enumerate(wrap(body, "sans", 13.5, cw - 30)):
            s.text(x, 166 + j * 21, line, "sans", 13.5, t["soft"])
    return s


def stack(t: dict) -> Svg:
    groups = [
        ("code/", ["JavaScript", "Python", "Java", "HTML / CSS", "React (learning)", "Git & GitHub"]),
        ("design/", ["Figma", "Photoshop", "Type & layout", "Colour systems", "Motion basics"]),
        ("tooling/", ["VS Code", "Vercel", "Notion", "Linear", "GitHub Pages"]),
        ("curious-about/", ["AI / LLMs", "Generative art", "Web 3D", "Audio & music tech", "Hardware"]),
    ]
    lh = 22
    H = 34 + 30 + 30 + lh * 7 + 30
    s = Svg(W, H, "damian@colombo ~ $ ls tools/")
    s.add(f'<rect x="0.5" y="0.5" width="{W - 1}" height="{H - 1}" rx="12" fill="{t["term_bg"]}" stroke="{t["term_line"]}"/>')
    s.add(f'<path d="M12.5 0.5h{W - 25}a12 12 0 0 1 12 12v21.5h-{W - 1}v-21.5a12 12 0 0 1 12-12z" fill="{t["term_bar"]}"/>')
    s.add(f'<line x1="0" y1="34" x2="{W}" y2="34" stroke="{t["term_line"]}"/>')
    dots(s, 22, 17.5, t)
    s.text(W / 2, 21.5, "damian@colombo: ~", "mono", 10.5, t["term_dim"], "middle")
    y0 = 70
    s.spans(32, y0, [("damian@colombo ~ $ ", "mono", 13, t["term_accent"], 0),
                     ("ls tools/", "mono", 13, t["term_text"], 0)])
    cw = (W - 64) / 4
    for i, (g, items) in enumerate(groups):
        x = 32 + i * cw
        s.text(x, y0 + lh + 6, g, "mono", 13, t["term_accent"])
        for j, it in enumerate(items):
            s.text(x, y0 + lh * (j + 2) + 6, it, "mono", 13, t["term_text"])
    yp = y0 + lh * 8 + 6
    s.text(32, yp, "damian@colombo ~ $", "mono", 13, t["term_accent"])
    cx = 32 + measure("damian@colombo ~ $ ", "mono", 13)
    s.add(f'<rect x="{cx:.1f}" y="{yp - 12}" width="8" height="15" fill="{t["term_accent"]}" class="cur"/>')
    s.css.append("@keyframes b{0%,49%{opacity:1}50%,100%{opacity:0}}.cur{animation:b 1.1s step-end infinite}")
    return s


PROJECTS = [
    dict(slug="interact-district-3220", title="Interact District 3220", host="interactdistrict3220.org",
         img="interact-district-3220.webp", tags="CLIENT · NEXT.JS · NONPROFIT",
         desc="Youth service district of ~3,500 students in 100+ school clubs across Sri Lanka and the Maldives."),
    dict(slug="aloys-travels", title="Aloys Travels", host="aloys-travels.com",
         img="aloys-travels.webp", tags="CLIENT · TRAVEL · DESIGN",
         desc="Travel company site with booking flows."),
    dict(slug="danella-de-cruz", title="Danella De Cruz", host="danelladc.com",
         img="danella-de-cruz.webp", tags="CLIENT · NEXT.JS · MUSIC",
         desc="Portfolio and booking site for a Colombo cover artist."),
    dict(slug="kahatagaha-graphite", title="Kahatagaha Graphite", host="ddc-endpoint.github.io/kgll-website",
         img="kahatagaha-graphite.png", tags="CONCEPT · HTML/CSS/JS · DESIGN",
         desc="Two homepage concepts, dark and light, for a Sri Lankan crystalline graphite producer."),
    dict(slug="personal-dashboard", title="Personal Dashboard", host="ddc-endpoint.github.io/personal-dashboard",
         img="personal-dashboard.webp", tags="TOOL · HTML/CSS/JS · GITHUB PAGES",
         desc="Self-updating homepage with RSS feeds, a reading queue and quick links."),
    dict(slug="this-portfolio", title="This Portfolio", host="damiandc.com",
         img="this-portfolio.png", tags="NEXT.JS · TAILWIND · FRAMER MOTION",
         desc="The site this profile is styled after. Made by hand, in Colombo."),
]


def card(t: dict, i: int, p: dict) -> Svg:
    CW, bar, ih = 440, 30, 275
    H = bar + ih + 112
    s = Svg(CW, H, f'{p["title"]} — {p["desc"]}')
    s.add(f'<clipPath id="c"><rect width="{CW}" height="{H}" rx="12"/></clipPath>')
    s.add(f'<g clip-path="url(#c)"><rect width="{CW}" height="{H}" fill="{t["panel"]}"/>')
    s.add(f'<rect width="{CW}" height="{bar}" fill="{t["term_bar"]}"/>')
    dots(s, 16, bar / 2, t, r=3.8, gap=12)
    pill = measure(p["host"], "mono", 9.5) + 22
    s.add(f'<rect x="{(CW - pill) / 2:.1f}" y="7" width="{pill:.1f}" height="16" rx="8" fill="{t["term_bg"]}"/>')
    s.text(CW / 2, 18.5, p["host"], "mono", 9.5, t["term_dim"], "middle")
    s.add(f'<image x="0" y="{bar}" width="{CW}" height="{ih}" preserveAspectRatio="xMidYMin slice" '
          f'href="{image_data(SRC / p["img"], 720, 450)}"/>')
    s.add(f'<line x1="0" y1="{bar + ih}" x2="{CW}" y2="{bar + ih}" stroke="{t["rule"]}"/>')
    y = bar + ih + 30
    s.spans(20, y, [(f"0{i + 1} — ", "mono-b", 11, t["faint"], 1.8),
                    (p["title"].upper(), "mono-b", 11, t["ink"], 1.8),
                    (" — 2026", "mono-b", 11, t["faint"], 1.8)])
    s.text(CW - 20, y, "↗", "mono", 13, t["electric"], "end")
    for j, line in enumerate(wrap(p["desc"], "sans", 13, CW - 40)[:2]):
        s.text(20, y + 24 + j * 19, line, "sans", 13, t["soft"])
    s.text(20, H - 18, p["tags"], "mono", 9.5, t["faint"], ls=1.6)
    s.add("</g>")
    s.add(f'<rect x="0.5" y="0.5" width="{CW - 1}" height="{H - 1}" rx="12" fill="none" stroke="{t["rule"]}"/>')
    return s


def contact(t: dict) -> Svg:
    H = 452
    s = Svg(W, H, "Got something in mind? hello@damiandc.com")
    s.add(f'<rect x="0.5" y="0.5" width="{W - 1}" height="{H - 1}" rx="14" fill="{t["bg"]}" stroke="{t["rule"]}"/>')
    # status row, as on the site
    s.text(52, 46, "AVAILABLE · 2026", "mono-b", 10.5, t["ink"], ls=2.2)
    s.add(f'<circle cx="40" cy="42.5" r="3.2" fill="{t["electric"]}" class="pulse"/>')
    s.css.append("@keyframes p{0%,100%{opacity:1}50%{opacity:.35}}.pulse{animation:p 2s ease-in-out infinite}")
    s.text(W - 36, 46, "COLOMBO · UTC+5:30", "mono", 10.5, t["faint"], "end", 1.8)
    s.spans(32, 134, [("Got something in ", "serif", 76, t["ink"], -1.8),
                      ("mind", "serif-i", 76, t["ink"], -1.8), ("?", "serif", 76, t["ink"], 0)])
    body = ("Need a website? I design and build them for businesses and creatives, and many "
            "go live within a couple of days. Internships, collaborations and good ideas are "
            "welcome too.")
    for i, line in enumerate(wrap(body, "sans", 14.5, 620)):
        s.text(36, 176 + i * 23, line, "sans", 14.5, t["soft"])
    rows = [("EMAIL", "hello@damiandc.com", "→"), ("WEB", "damiandc.com", "↗"),
            ("LINKEDIN", "in/damian-de-cruz", "↗")]
    y0 = 262
    for i, (k, v, arrow) in enumerate(rows):
        y = y0 + i * 42
        s.add(f'<line x1="36" y1="{y}" x2="{W - 36}" y2="{y}" stroke="{t["rule"]}"/>')
        s.text(36, y + 27, k, "mono", 10.5, t["faint"], ls=1.8)
        s.text(150, y + 27, v, "mono-m", 13.5, t["ink"])
        s.text(W - 36, y + 27, arrow, "mono", 14, t["electric"], "end")
    s.add(f'<line x1="36" y1="{y0 + 126}" x2="{W - 36}" y2="{y0 + 126}" stroke="{t["rule"]}"/>')
    fy = H - 24
    s.text(36, fy, "© 2026 DAMIAN DE CRUZ · TRADING AS DDC WEB SERVICES", "mono", 9.5, t["faint"], ls=1.5)
    s.text(W / 2 + 120, fy + 1, "Made by hand, in Colombo.", "serif-i", 16, t["soft"], "middle")
    s.text(W - 36, fy, "V:04 / ALWAYS EVOLVING", "mono", 9.5, t["faint"], "end", 1.5)
    return s


# --------------------------------------------------------------------------
# Contribution calendar (regenerated daily by .github/workflows/activity.yml)
# --------------------------------------------------------------------------
LOGIN = "DDC-endpoint"
CELL_COLORS = {
    "light": ["#E6E9EE", "#BFD7FB", "#7EAEF7", "#3B82F6", "#1D4ED8"],
    "dark": ["#173158", "#1E3F73", "#2D5496", "#3B82F6", "#93C5FD"],
}
LEVELS = ["NONE", "FIRST_QUARTILE", "SECOND_QUARTILE", "THIRD_QUARTILE", "FOURTH_QUARTILE"]


def fetch_calendar(token: str) -> dict:
    query = """query($login:String!){user(login:$login){contributionsCollection{
      contributionCalendar{totalContributions weeks{contributionDays{
        date contributionCount contributionLevel weekday}}}}}}"""
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": query, "variables": {"login": LOGIN}}).encode(),
        headers={"Authorization": f"bearer {token}", "User-Agent": "profile-readme-build"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        body = json.load(r)
    if "errors" in body:
        raise SystemExit(f"GraphQL error: {body['errors']}")
    return body["data"]["user"]["contributionsCollection"]["contributionCalendar"]


def streaks(days: list[dict]) -> tuple[int, int]:
    longest = run = 0
    for d in days:
        run = run + 1 if d["contributionCount"] else 0
        longest = max(longest, run)
    current = 0
    tail = days[:-1] if days and not days[-1]["contributionCount"] else days  # today may be empty so far
    for d in reversed(tail):
        if not d["contributionCount"]:
            break
        current += 1
    return longest, current


def activity(t: dict, mode: str, cal: dict) -> Svg:
    weeks = cal["weeks"]
    days = [d for w in weeks for d in w["contributionDays"]]
    total = cal["totalContributions"]
    longest, current = streaks(days)
    best = max(days, key=lambda d: d["contributionCount"])
    fmt = lambda iso: dt.date.fromisoformat(iso).strftime("%d %b %Y").lstrip("0").upper()
    colors = CELL_COLORS[mode]

    pad = 32
    pitch = (W - 2 * pad) / (len(weeks) - 0.2)  # last cell ends flush with the right padding
    size = pitch * 0.8
    gy = 150
    H = gy + 7 * pitch + 108
    s = Svg(W, H, f"{total:,} contributions in the last year")
    s.add(f'<rect x="0.5" y="0.5" width="{W - 1}" height="{H - 1}" rx="14" fill="{t["panel"]}" stroke="{t["rule"]}"/>')
    s.text(pad, 44, "LAST 12 MONTHS", "mono-m", 10.5, t["faint"], ls=2.2)
    s.text(W - pad, 44, f"{fmt(days[0]['date'])} → {fmt(days[-1]['date'])}", "mono", 10.5, t["faint"], "end", 1.6)
    s.spans(pad - 2, 104, [(f"{total:,}", "serif", 58, t["ink"], -1.5),
                           (" contributions", "serif-i", 58, t["electric"], -1.5),
                           (".", "serif", 58, t["ink"], 0)])

    # month labels at the first week that starts in a new month
    last = None
    for i, w in enumerate(weeks):
        m = dt.date.fromisoformat(w["contributionDays"][0]["date"]).month
        if m != last and i < len(weeks) - 2:
            if last is not None or w["contributionDays"][0]["date"][8:] <= "07":
                s.text(pad + i * pitch, gy - 10, dt.date(2000, m, 1).strftime("%b").upper(),
                       "mono", 9.5, t["faint"], ls=1.4)
            last = m

    by_level: dict[int, list[str]] = {}
    for i, w in enumerate(weeks):
        for d in w["contributionDays"]:
            x, y = pad + i * pitch, gy + d["weekday"] * pitch
            by_level.setdefault(LEVELS.index(d["contributionLevel"]), []).append(
                f"M{x:.1f} {y:.1f}h{size:.1f}v{size:.1f}h-{size:.1f}z")
    for lvl, segs in sorted(by_level.items()):
        s.add(f'<path d="{"".join(segs)}" fill="{colors[lvl]}"/>')
    # today: outlined and pulsing
    lw = weeks[-1]["contributionDays"][-1]
    tx, ty = pad + (len(weeks) - 1) * pitch, gy + lw["weekday"] * pitch
    s.add(f'<rect x="{tx - 2:.1f}" y="{ty - 2:.1f}" width="{size + 4:.1f}" height="{size + 4:.1f}" rx="2.5" '
          f'fill="none" stroke="{t["electric"]}" stroke-width="1.4" class="pulse"/>')
    s.css.append("@keyframes p{0%,100%{opacity:1}50%{opacity:.25}}.pulse{animation:p 2s ease-in-out infinite}")

    # stats row
    sy = gy + 7 * pitch + 26
    s.add(f'<line x1="{pad}" y1="{sy}" x2="{W - pad}" y2="{sy}" stroke="{t["rule"]}"/>')
    days_word = lambda n: f"{n} day" if n == 1 else f"{n} days"
    stats = [("LONGEST STREAK", days_word(longest)), ("CURRENT STREAK", days_word(current)),
             ("BEST DAY", f"{best['contributionCount']} · {fmt(best['date'])[:-5].title()}")]
    for i, (k, v) in enumerate(stats):
        x = pad + i * 210
        s.text(x, sy + 30, k, "mono", 9.5, t["faint"], ls=1.8)
        s.text(x, sy + 60, v, "serif", 26, t["ink"])
    # legend: LESS ■■■■■ MORE, right-aligned on the value baseline
    s.text(W - pad, sy + 56, "MORE", "mono", 9.5, t["faint"], "end", 1.6)
    sx = W - pad - measure("MORE", "mono", 9.5, 1.6) - 10 - (5 * 16 - 4)
    for i, c in enumerate(colors):
        s.add(f'<rect x="{sx + i * 16:.1f}" y="{sy + 46}" width="12" height="12" fill="{c}"/>')
    s.text(sx - 10, sy + 56, "LESS", "mono", 9.5, t["faint"], "end", 1.6)
    return s


def build_activity() -> bool:
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        print("GITHUB_TOKEN not set: skipping activity calendar")
        return False
    cal = fetch_calendar(token)
    for mode, t in THEMES.items():
        write(f"activity-{mode}.svg", activity(t, mode, cal))
    return True


# --------------------------------------------------------------------------
def write(name: str, svg: Svg) -> None:
    path = OUT / name
    path.write_text(svg.render(), encoding="utf-8")
    print(f"{path.relative_to(ROOT)}  {path.stat().st_size / 1024:.0f} KB")


def main() -> None:
    OUT.mkdir(exist_ok=True)
    if "--activity" in sys.argv:
        build_activity()
        return
    sections = [
        ("01", "About", "002", ("Notes on the ", "maker", ".")),
        ("02", "Stack", "003", ("Tools of the ", "trade", ".")),
        ("03", "Selected work", "004", ("A small but ", "growing", " shelf.")),
        ("04", "Activity", "005", ("A year of ", "making", ".")),
        ("05", "Contact", "006", None),  # the contact card carries its own headline
    ]
    for mode, t in THEMES.items():
        write(f"hero-{mode}.svg", hero(t))
        write(f"about-{mode}.svg", about(t))
        write(f"stack-{mode}.svg", stack(t))
        write(f"contact-{mode}.svg", contact(t))
        for num, label, idx, headline in sections:
            slug = re.sub(r"[^a-z]+", "-", label.lower()).strip("-")
            write(f"h{num}-{slug}-{mode}.svg", header(t, num, label, idx, headline))
        for i, p in enumerate(PROJECTS):
            write(f"work-{p['slug']}-{mode}.svg", card(t, i, p))
    build_activity()


if __name__ == "__main__":
    main()
