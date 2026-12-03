"""Generate the themed SVGs used by the profile README.

Mirrors damiandc.com (v:05): ivory / deep-navy / electric-blue palette, Instrument
Serif display type, Manrope body, JetBrains Mono labels. Every SVG is written twice
(light + dark) and embeds only the glyphs it uses, so GitHub renders the real
fonts even though READMEs cannot load CSS or web fonts.

Run:  pip install fonttools brotli pillow
      python scripts/build.py
"""

from __future__ import annotations

import base64
import io
import re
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
# Design tokens (taken from damiandc.com's computed colours, light + dark)
# --------------------------------------------------------------------------
THEMES = {
    "light": dict(
        bg="#F6F6F1", panel="#FBFBF7", ink="#0B1F3A", soft="#16315A",
        faint="#5A6B82", electric="#2563EB", rule="#D9DEE6", mist="#EEF4FD",
        # browser chrome on the work cards follows the theme
        bar="#EEF4FD", dot="#C9D3E1", pill="#F6F6F1", pill_text="#5A6B82",
        # terminal keeps the site's dark "lab" look in both themes
        term_bg="#0B1F3A", term_bar="#112646", term_line="#2A3F63",
        term_text="#F6F6F1", term_dim="#8EA1C0", term_accent="#60A5FA",
    ),
    "dark": dict(
        bg="#06142A", panel="#0F2442", ink="#F6F6F1", soft="#A2B4D0",
        faint="#8EA1C0", electric="#3B82F6", rule="#2A3F63", mist="#142C52",
        bar="#142C52", dot="#2A3F63", pill="#06142A", pill_text="#8EA1C0",
        term_bg="#112646", term_bar="#0F2442", term_line="#2A3F63",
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


def flow(runs: list[tuple[str, str, str]], size: float, width: float, ls: float = 0):
    """Wrap mixed-font text. runs: (text, font key, fill).

    Returns lines of merged (text, key, fill) runs plus each line's width.
    """
    words = [(w, key, fill) for text, key, fill in runs for w in text.split()]
    lines, cur, cur_w = [], [], 0.0
    for w, key, fill in words:
        ww = measure(w, key, size, ls)
        sp = measure(" ", key, size, ls) if cur else 0
        if cur and cur_w + sp + ww > width:
            lines.append((cur, cur_w))
            cur, cur_w, sp = [], 0.0, 0
        cur.append((w, key, fill))
        cur_w += sp + ww
    if cur:
        lines.append((cur, cur_w))
    out = []
    for words_, lw in lines:
        merged: list[list[str]] = []
        for w, key, fill in words_:
            if merged and merged[-1][1] == key and merged[-1][2] == fill:
                merged[-1][0] += " " + w
            else:
                if merged:
                    merged[-1][0] += " "
                merged.append([w, key, fill])
        out.append(([tuple(m) for m in merged], lw))
    return out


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
            f'<text x="{x:g}" y="{y:g}" text-anchor="{anchor}" xml:space="preserve"{extra}>'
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
        style = "".join(faces) + "".join(dict.fromkeys(self.css))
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
    from PIL import Image  # only the work cards need Pillow

    im = Image.open(path).convert("RGB")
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


def dots(svg: Svg, x: float, y: float, fill: str, r=4.5, gap=14) -> None:
    for i in range(3):
        svg.add(f'<circle cx="{x + i * gap:g}" cy="{y:g}" r="{r}" fill="{fill}"/>')


PULSE = "@keyframes p{0%,100%{opacity:1}50%{opacity:.35}}.pulse{animation:p 2s ease-in-out infinite}"


def frame(s: Svg, t: dict, fill: str, rx: float = 14) -> None:
    s.add(f'<rect x="0.5" y="0.5" width="{s.w - 1}" height="{s.h - 1}" rx="{rx}" '
          f'fill="{fill}" stroke="{t["rule"]}"/>')


# --------------------------------------------------------------------------
# Blocks
# --------------------------------------------------------------------------
def hero(t: dict) -> Svg:
    """The site's name stage, without the photo: HUD corners around the wordmark."""
    H = 340
    s = Svg(W, H, "Damian De Cruz — Creative technologist · Colombo")
    s.add(
        "<defs>"
        f'<radialGradient id="glow" cx="0.5" cy="0.62" r="0.55">'
        f'<stop offset="0" stop-color="{t["electric"]}" stop-opacity="0.14"/>'
        f'<stop offset="1" stop-color="{t["electric"]}" stop-opacity="0"/></radialGradient>'
        "</defs>"
    )
    frame(s, t, t["bg"])
    s.add(f'<rect x="1" y="1" width="{W - 2}" height="{H - 2}" rx="13" fill="url(#glow)"/>')

    # corner brackets, as on the site's stage
    m, L = 28, 11
    for cx, cy, dx, dy in [(m, m, 1, 1), (W - m, m, -1, 1), (m, H - m, 1, -1), (W - m, H - m, -1, -1)]:
        s.add(f'<path d="M{cx} {cy + dy * L}V{cy}H{cx + dx * L}" fill="none" stroke="{t["faint"]}" stroke-width="1.2"/>')

    # top left: player tag
    s.text(m + 20, m + 9, "P1 · DAMIAN DE CRUZ", "mono-m", 10.5, t["faint"], ls=2.4)
    # top right: status
    s.text(W - m - 20, m + 9, "ONLINE", "mono-b", 10.5, t["ink"], "end", 2.4)
    ow = measure("ONLINE", "mono-b", 10.5, 2.4)
    s.add(f'<circle cx="{W - m - 20 - ow - 9:.1f}" cy="{m + 5.5}" r="3.2" fill="{t["electric"]}" class="pulse"/>')
    s.css.append(PULSE)
    s.text(W - m - 20, m + 28, "Building websites", "mono", 10.5, t["soft"], "end")

    # wordmark, sized to fill the stage
    runs = [("DAMIAN ", "serif"), ("DE", "serif-i"), (" CRUZ", "serif"), (".", "serif")]
    base = sum(measure(txt, key, 100, -2) for txt, key in runs)
    size = 100 * (W - 2 * 56) / base
    ls = -2 * size / 100
    fills = [t["ink"], t["electric"], t["ink"], t["ink"]]
    s.spans(W / 2, 222, [(txt, key, size, f, ls) for (txt, key), f in zip(runs, fills)], "middle")

    # bottom left: XP bar (70% of the way to level 3)
    y = H - m - 3
    s.text(m + 20, y, "XP", "mono-m", 10.5, t["faint"], ls=2.4)
    x0 = m + 20 + measure("XP", "mono-m", 10.5, 2.4) + 10
    for i in range(10):
        s.add(f'<rect x="{x0 + i * 7:.1f}" y="{y - 7.5}" width="5" height="5" '
              f'fill="{t["soft"] if i < 7 else t["rule"]}"/>')
    s.text(x0 + 70 + 10, y, "LVL 2", "mono-m", 10.5, t["faint"], ls=2.4)
    # bottom right: tagline
    s.text(W - m - 20, y + 1, "Creative technologist · Colombo", "sans", 15, t["soft"], "end")
    return s


def header(t: dict, num: str, label: str, note: str = "", headline=None) -> Svg:
    """Section label row, plus the site's serif headline with one italic blue word.

    headline: (before, italic word, after) or None for a label-only header.
    """
    H = 136 if headline else 56
    s = Svg(W, H, f"§ {num} — {label}" + (f": {''.join(headline)}" if headline else ""))
    s.text(2, 30, f"§ {num} — {label.upper()}", "mono-m", 11, t["electric"], ls=2.4)
    if note:
        s.text(W - 2, 30, note.upper(), "mono", 11, t["faint"], "end", 2.4)
    s.add(f'<line x1="0" y1="45" x2="{W}" y2="45" stroke="{t["rule"]}"/>')
    if headline:
        a, b, c = headline
        s.spans(-1, 112, [(a, "serif", 58, t["ink"], -1.4), (b, "serif-i", 58, t["electric"], -1.4),
                          (c, "serif", 58, t["ink"], 0)])
    return s


def about(t: dict) -> Svg:
    statement = [
        ("I’m Damian, a", "serif", t["ink"]),
        ("creative technologist", "serif-i", t["electric"]),
        ("and freelance web designer in Colombo, in my second year of", "serif", t["ink"]),
        ("BSc (Hons) Computer Science", "serif-i", t["ink"]),
        ("at the", "serif", t["ink"]),
        ("Informatics Institute of Technology.", "serif-i", t["ink"]),
    ]
    cols = [
        ("WHAT I BUILD",
         "Small, sharp websites for businesses and creatives in Colombo and beyond, plus "
         "my own tools and generative experiments. Most of it sits at the edge of "
         "software and design.", "SERVICES & PRICING →"),
        ("HOW I WORK",
         "Quietly obsessive about details, and fast. Most client sites go from brief to "
         "live in a couple of days. I learn fastest by shipping, and I’m always open to "
         "projects worth building.", None),
    ]
    size, lh = 38, 44
    lines = flow(statement, size, W - 140, -0.6)
    col_w, body, blh = 330, 14.5, 23
    bodies = [wrap(b, "sans", body, col_w) for _, b, _ in cols]
    top = 70
    cy = top + len(lines) * lh + 34
    H = int(cy + 34 + max(len(b) for b in bodies) * blh + 70)
    s = Svg(W, H, "I’m Damian, a creative technologist and freelance web designer in Colombo, "
                  "in my second year of BSc (Hons) Computer Science at the Informatics Institute of Technology.")
    frame(s, t, t["bg"])
    for i, (runs, _) in enumerate(lines):
        s.spans(W / 2, top + 30 + i * lh, [(txt, key, size, fill, -0.6) for txt, key, fill in runs], "middle")
    for i, ((label, _, link), blines) in enumerate(zip(cols, bodies)):
        cx = W / 2 + (i * 2 - 1) * (col_w / 2 + 30)
        s.text(cx, cy, label, "mono-m", 10, t["electric"], "middle", 2.6)
        for j, line in enumerate(blines):
            s.text(cx, cy + 34 + j * blh, line, "sans", body, t["soft"], "middle")
        if link:
            s.text(cx, cy + 34 + len(blines) * blh + 16, link, "mono-m", 10, t["electric"], "middle", 2.4)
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
    s.add(f'<line x1="0" y1="34" x2="{W}" y2="34" stroke="{t["term_line"]}"/>')
    dots(s, 22, 17.5, t["term_line"])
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


# The five favourites on damiandc.com's home page, in the site's order.
PROJECTS = [
    dict(slug="aloys-travels", title="Aloys Travels", host="aloys-travels.com",
         tags="CLIENT WORK · TRAVEL · ASTRO",
         desc="Website for a travel company: clean booking flows and a design that sells the journey."),
    dict(slug="danella-de-cruz", title="Danella De Cruz", host="danelladc.com",
         tags="CLIENT WORK · MUSIC · NEXT.JS",
         desc="Portfolio and booking site for a Colombo cover artist: her music, story and schedule on one stage."),
    dict(slug="interact-district-3220", title="Interact District 3220", host="interactdistrict3220.org",
         tags="CLIENT WORK · NONPROFIT · NEXT.JS",
         desc="About 3,500 students in more than 100 school clubs across Sri Lanka and the Maldives."),
    dict(slug="spades-solutions", title="Spades Solutions", host="ddc-endpoint.github.io/spades-solutions",
         tags="CLIENT DESIGN · BUSINESS · HTML/CSS/JS",
         desc="Custom apparel and event logistics on one site, each service with its own lane and quote button."),
    dict(slug="personal-dashboard", title="Personal Dashboard", host="ddc-endpoint.github.io/personal-dashboard",
         tags="PERSONAL · GITHUB ACTIONS · GITHUB PAGES",
         desc="A self-updating homepage I open every morning, with RSS feeds, a reading queue and quick links."),
]

CW, BAR, IH = 440, 30, 275
CH = BAR + IH + 112


def card(t: dict, i: int, p: dict) -> Svg:
    """A browser-framed project card; frame, chrome and text all follow the theme."""
    s = Svg(CW, CH, f'{p["title"]} — {p["desc"]}')
    s.add(f'<clipPath id="c"><rect width="{CW}" height="{CH}" rx="12"/></clipPath>')
    s.add(f'<g clip-path="url(#c)"><rect width="{CW}" height="{CH}" fill="{t["panel"]}"/>')
    s.add(f'<rect width="{CW}" height="{BAR}" fill="{t["bar"]}"/>')
    s.add(f'<line x1="0" y1="{BAR - 0.5}" x2="{CW}" y2="{BAR - 0.5}" stroke="{t["rule"]}"/>')
    dots(s, 16, BAR / 2, t["dot"], r=3.8, gap=12)
    pill = measure(p["host"], "mono", 9.5) + 22
    s.add(f'<rect x="{(CW - pill) / 2:.1f}" y="7" width="{pill:.1f}" height="16" rx="8" '
          f'fill="{t["pill"]}" stroke="{t["rule"]}"/>')
    s.text(CW / 2, 18.5, p["host"], "mono", 9.5, t["pill_text"], "middle")
    s.add(f'<image x="0" y="{BAR}" width="{CW}" height="{IH}" preserveAspectRatio="xMidYMin slice" '
          f'href="{image_data(SRC / (p["slug"] + ".webp"), 720, 450)}"/>')
    s.add(f'<line x1="0" y1="{BAR + IH}" x2="{CW}" y2="{BAR + IH}" stroke="{t["rule"]}"/>')
    y = BAR + IH + 30
    s.spans(20, y, [(f"0{i + 1} — ", "mono-b", 11, t["faint"], 1.8),
                    (p["title"].upper(), "mono-b", 11, t["ink"], 1.8),
                    (" — 2026", "mono-b", 11, t["faint"], 1.8)])
    s.text(CW - 20, y, "↗", "mono", 13, t["electric"], "end")
    for j, line in enumerate(wrap(p["desc"], "sans", 13, CW - 40)[:2]):
        s.text(20, y + 24 + j * 19, line, "sans", 13, t["soft"])
    s.text(20, CH - 18, p["tags"], "mono", 9.5, t["faint"], ls=1.6)
    s.add("</g>")
    s.add(f'<rect x="0.5" y="0.5" width="{CW - 1}" height="{CH - 1}" rx="12" fill="none" stroke="{t["rule"]}"/>')
    return s


def next_card(t: dict) -> Svg:
    """The site's 'Your project next.' slot, filling the last cell of the grid."""
    s = Svg(CW, CH, "Your project next. Start a project")
    s.add(f'<rect x="0.75" y="0.75" width="{CW - 1.5}" height="{CH - 1.5}" rx="12" fill="{t["bg"]}" '
          f'stroke="{t["faint"]}" stroke-width="1.2" stroke-dasharray="5 6"/>')
    s.text(28, 48, f"0{len(PROJECTS) + 1} — OPEN SLOT", "mono-b", 11, t["faint"], ls=1.8)
    s.spans(26, CH / 2 + 4, [("Your project ", "serif", 52, t["ink"], -1.2)])
    s.spans(26, CH / 2 + 58, [("next", "serif-i", 52, t["electric"], -1.2), (".", "serif", 52, t["ink"], 0)])
    label = "START A PROJECT  →"
    pw = measure(label, "mono-b", 10.5, 2.2) + 40
    y = CH - 72
    s.add(f'<rect x="28" y="{y}" width="{pw:.1f}" height="38" rx="19" fill="none" stroke="{t["ink"]}"/>')
    s.text(48, y + 23.5, label, "mono-b", 10.5, t["ink"], ls=2.2)
    return s


def footer(t: dict) -> Svg:
    """The site's v:05 footer card."""
    H = 430
    s = Svg(W, H, "Damian De Cruz — hello@damiandc.com · Request CV · WhatsApp · LinkedIn · GitHub · Instagram · Discord")
    frame(s, t, t["mist"], rx=26)
    pad = 48
    s.spans(pad - 4, 150, [("Damian De Cruz", "serif", 122, t["ink"], -3.5)])

    # nav row
    x = pad
    for item in ["HOME", "WORK", "SERVICES", "PRIVACY"]:
        s.text(x, 222, item, "mono-b", 10.5, t["ink"], ls=2.4)
        x += measure(item, "mono-b", 10.5, 2.4) + 22

    def pill(x, y, label, h=36, right=False):
        w = measure(label, "mono-b", 10, 2.2) + 36
        if right:
            x -= w
        s.add(f'<rect x="{x:.1f}" y="{y}" width="{w:.1f}" height="{h}" rx="{h / 2}" fill="none" stroke="{t["ink"]}" stroke-opacity="0.55"/>')
        s.text(x + 18, y + h / 2 + 3.6, label, "mono-b", 10, t["ink"], ls=2.2)
        return w

    # contact row
    y = 252
    w = pill(pad, y, "REQUEST CV  →", 40)
    s.text(pad + w + 24, y + 25, "hello@damiandc.com", "sans", 16, t["soft"])
    ex = pad + w + 24 + measure("hello@damiandc.com", "sans", 16) + 24
    s.text(ex, y + 24, "WHATSAPP ↗", "mono-b", 10, t["ink"], ls=2.2)

    # socials, right-aligned
    x = W - pad
    for label in reversed(["LINKEDIN", "GITHUB", "INSTAGRAM", "DISCORD"]):
        x -= pill(x, 204, label, right=True) + 10

    s.add(f'<line x1="{pad}" y1="{H - 72}" x2="{W - pad}" y2="{H - 72}" stroke="{t["rule"]}"/>')
    s.text(pad, H - 40, "© 2026", "mono", 10.5, t["faint"], ls=2.2)
    s.text(W / 2, H - 39, "Made by hand, in Colombo.", "serif-i", 17, t["soft"], "middle")
    s.text(W - pad, H - 40, "v:05", "mono", 10.5, t["faint"], "end", 2.2)
    return s


# --------------------------------------------------------------------------
def write(name: str, svg: Svg) -> None:
    path = OUT / name
    path.write_text(svg.render(), encoding="utf-8")
    print(f"{path.relative_to(ROOT)}  {path.stat().st_size / 1024:.0f} KB")


def main() -> None:
    OUT.mkdir(exist_ok=True)
    sections = [
        ("01", "About", "Notes on the maker", None),  # the statement carries the headline
        ("02", "Selected work", "", ("A small but ", "growing", " shelf.")),
        ("03", "Stack", "", ("Tools of the ", "trade", ".")),
    ]
    for mode, t in THEMES.items():
        write(f"hero-{mode}.svg", hero(t))
        write(f"about-{mode}.svg", about(t))
        write(f"stack-{mode}.svg", stack(t))
        write(f"footer-{mode}.svg", footer(t))
        write(f"work-next-{mode}.svg", next_card(t))
        for num, label, note, headline in sections:
            slug = re.sub(r"[^a-z]+", "-", label.lower()).strip("-")
            write(f"h{num}-{slug}-{mode}.svg", header(t, num, label, note, headline))
        for i, p in enumerate(PROJECTS):
            write(f"work-{p['slug']}-{mode}.svg", card(t, i, p))


if __name__ == "__main__":
    main()
