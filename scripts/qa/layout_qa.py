#!/usr/bin/env python3
"""
layout_qa.py — static layout model of an email at desktop (640px) and mobile (320px) widths,
compared against the Figma desktop/mobile frames. Imported by email_qa.py (`layout` check).

Why this exists: a visual pass over full-length client screenshots misses small geometry bugs —
e.g. a divider 90%-of-90% wide on mobile while the Figma divider is flush with its card. This
module computes the horizontal extent of every divider, card, band, button and image the email
draws, in both modes, by applying the inline styles plus the mobile @media classes (w-90, w-100,
img-w-*, mobile-hidden, cta-mobile-full-width, font-size-*, …), and then:

  1. Self-consistency (no Figma needed)
     - dividers that line up on desktop but not on mobile
     - a divider / card flush with its container on desktop but not on mobile
     - nested percentage width classes under something drawn (w-90 inside w-90 = 81%)
     - fixed-px elements wider than the 320px mobile viewport (horizontal scroll / zoom-out)
  2. Figma 1:1 (needs the Figma PDF(s); uses parse_creative_pdf.analyze_page)
     - dividers: count, x-extent, colour, flush-with-card
     - background bands: colour sequence
     - cards / panels / buttons: count, x-extent, colour
     - images: x-extent / width
     - typography: font size (desktop inline vs desktop frame, mobile class vs mobile frame),
       line-height, colour, alignment for every body text block that can be matched to Figma

Heights / vertical spacing can't be derived statically — that is what figma_compare.py's
side-by-side slices are for.
"""
import os, re, sys
from difflib import SequenceMatcher

try:
    from bs4 import Comment, Tag, NavigableString
except ImportError:
    sys.exit("Missing dependency: pip install beautifulsoup4")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))  # .claude/scripts for parse_creative_pdf

DESKTOP_W, MOBILE_W = 640, 320
TOL = {"desktop": 4.0, "mobile": 6.0}      # px per edge; w-90 at 320 (16px gutter) vs a 20px Figma gutter = 4px
FLUSH = 1.5                                 # px: "touches its container edge"
COLOR_TOL = 18                              # RGB euclidean distance treated as the same colour
SKIP_TAGS = {"style", "script", "head", "title", "meta", "link", "br"}
TEXT_TAGS = ("p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "td", "th", "div", "span", "a")


# ----------------------------------------------------------------------------- CSS
def _decls(body):
    out = {}
    for d in body.split(";"):
        if ":" not in d:
            continue
        k, v = d.split(":", 1)
        k, v = k.strip().lower(), v.strip()
        imp = "!important" in v.lower()
        v = re.sub(r"!\s*important", "", v, flags=re.I).strip().lower()
        if k:
            out[k] = (v, imp)
    return out


def _parse_compound(s):
    """'td.mobile' → ('td', {'mobile'}, None). Returns None for selectors we can't evaluate."""
    if re.search(r"[\[\]:>+~*]", s):
        return None
    m = re.fullmatch(r"([a-zA-Z][\w-]*)?((?:[.#][\w-]+)*)", s)
    if not m:
        return None
    tag = (m.group(1) or "").lower() or None
    classes = set(re.findall(r"\.([\w-]+)", m.group(2)))
    ids = re.findall(r"#([\w-]+)", m.group(2))
    return tag, classes, (ids[0] if ids else None)


def _rules(css_block):
    rules = []
    for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css_block):
        decls = _decls(body)
        if not decls:
            continue
        for one in sel.split(","):
            parts = one.strip().split()
            if not parts:
                continue
            comp = [_parse_compound(p) for p in parts]
            if any(c is None for c in comp):
                continue
            rules.append((comp, decls))
    return rules


def parse_css(css):
    """Return (base_rules, mobile_rules). Mobile = @media blocks with a max-width ≤ 640px."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    base, mobile, i, out = [], [], 0, []
    while True:
        m = re.search(r"@media([^{]*)\{", css[i:])
        if not m:
            out.append(css[i:])
            break
        start = i + m.start()
        out.append(css[i:start])
        depth, j = 1, i + m.end()
        while j < len(css) and depth:
            depth += {"{": 1, "}": -1}.get(css[j], 0)
            j += 1
        cond, inner = m.group(1).lower(), css[i + m.end(): j - 1]
        mw = re.search(r"max-(?:device-)?width\s*:\s*(\d+)", cond)
        if mw and int(mw.group(1)) <= 640 and "prefers-color-scheme" not in cond:
            mobile += _rules(inner)
        i = j
    base = _rules("".join(out))
    return base, mobile


def _match_compound(el, comp):
    tag, classes, idv = comp
    if tag and el.name != tag:
        return False
    if classes and not classes <= set(el.get("class") or []):
        return False
    if idv and el.get("id") != idv:
        return False
    return True


def _matches(el, compounds):
    if not _match_compound(el, compounds[-1]):
        return False
    need = list(compounds[:-1])
    for p in el.parents:
        if not need:
            break
        if isinstance(p, Tag) and _match_compound(p, need[-1]):
            need.pop()
    return not need


class Styler:
    def __init__(self, css):
        self.base, self.mobile = parse_css(css)
        self.cache = {}

    def style(self, el, mode):
        key = (id(el), mode)
        if key in self.cache:
            return self.cache[key]
        st = {}
        for comp, decls in self.base:
            if _matches(el, comp):
                st.update({k: v for k, (v, _) in decls.items()})
        inline = _decls(el.get("style") or "")
        st.update({k: v for k, (v, _) in inline.items()})
        if mode == "mobile":
            for comp, decls in self.mobile:
                if _matches(el, comp):
                    for k, (v, imp) in decls.items():
                        if imp or k not in inline:
                            st[k] = v
        _expand(st)
        self.cache[key] = st
        return st


def _expand(st):
    """Expand padding / margin / border shorthands we rely on."""
    for prop in ("padding", "margin"):
        if prop in st:
            vals = st[prop].split()
            if 1 <= len(vals) <= 4:
                t, r, b, l = (vals * 4)[:4] if len(vals) == 1 else \
                    (vals[0], vals[1], vals[0], vals[1]) if len(vals) == 2 else \
                    (vals[0], vals[1], vals[2], vals[1]) if len(vals) == 3 else vals
                for side, v in zip(("top", "right", "bottom", "left"), (t, r, b, l)):
                    st.setdefault(f"{prop}-{side}", v)
    if "border" in st:
        for side in ("top", "right", "bottom", "left"):
            st.setdefault(f"border-{side}", st["border"])


def px(v, ref=None):
    """'20px' → 20; '90%' → 0.9*ref; 'auto'/'' → None."""
    if v is None:
        return None
    v = str(v).strip().lower()
    m = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*(px)?", v)
    if m:
        return float(m.group(1))
    m = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*%", v)
    if m and ref is not None:
        return float(m.group(1)) / 100 * ref
    return None


def border_of(v):
    """'1px solid #d1d2d4' → (1.0, '#d1d2d4'); None if no visible border."""
    if not v or "none" in v or "hidden" in v:
        return None
    w = re.search(r"(\d+(?:\.\d+)?)px", v)
    width = float(w.group(1)) if w else (1.0 if re.search(r"solid|dashed|dotted|thin", v) else 0)
    if width <= 0:
        return None
    c = re.search(r"#[0-9a-f]{3,6}\b|rgba?\([^)]*\)|\b(?:white|black|transparent)\b", v)
    return width, norm_color(c.group(0)) if c else None


def norm_color(c):
    if not c:
        return None
    c = c.strip().lower()
    names = {"white": "#ffffff", "black": "#000000"}
    if c in names:
        return names[c]
    if c == "transparent":
        return None
    m = re.fullmatch(r"#([0-9a-f]{3})", c)
    if m:
        return "#" + "".join(ch * 2 for ch in m.group(1))
    if re.fullmatch(r"#[0-9a-f]{6}", c):
        return c
    m = re.fullmatch(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*([\d.]+))?\s*\)", c)
    if m:
        if m.group(4) is not None and float(m.group(4)) == 0:
            return None
        return "#%02x%02x%02x" % tuple(int(m.group(i)) for i in (1, 2, 3))
    return None


def color_dist(a, b):
    if not a or not b:
        return 999
    ra = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    rb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return sum((x - y) ** 2 for x, y in zip(ra, rb)) ** 0.5


def same_color(a, b):
    return color_dist(a, b) <= COLOR_TOL


# ----------------------------------------------------------------------------- layout
class Node:
    __slots__ = ("el", "kind", "x0", "x1", "color", "bw", "side", "radius", "order", "pct_chain", "label", "container", "est")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))

    @property
    def w(self):
        return self.x1 - self.x0

    def span(self):
        return f"{self.x0:.0f}–{self.x1:.0f} ({self.w:.0f}px)"


def _hidden(st, mode):
    if st.get("display") == "none":
        return True
    if st.get("max-height", "").startswith("0") and st.get("overflow") == "hidden":
        return True
    if (st.get("height", "").startswith("0") and st.get("overflow") == "hidden"):
        return True
    if mode == "desktop" and st.get("mso-hide") == "all" and st.get("display") == "none":
        return True
    return False


def _bg(st):
    c = norm_color(st.get("background-color")) or norm_color(st.get("background"))
    if not c:
        m = re.search(r"linear-gradient\(\s*(#[0-9a-f]{3,6})", st.get("background-image", "") + st.get("background", ""))
        c = norm_color(m.group(1)) if m else None
    return c


def _radius(st):
    return any(k.endswith("radius") and px(v.split()[0] if v else v) not in (None, 0.0) for k, v in st.items() if "radius" in k)


def _label(el):
    """Short human label: the nearest text before (or inside) the element."""
    if el.name == "img":
        return "img alt “" + (el.get("alt") or "")[:40] + "”"
    t = el.get_text(" ", strip=True)
    if t and len(t) > 2:
        return t[:45]
    for s in el.find_all_previous(string=True, limit=200):
        if isinstance(s, Comment) or s.parent is None or s.parent.name in ("style", "script", "title"):
            continue
        txt = s.strip()
        if len(txt) > 2:
            return "after “" + re.sub(r"\s+", " ", txt)[:40] + "”"
    return el.name


class Layout:
    """Horizontal layout of one email in one mode."""

    def __init__(self, soup, styler, mode, width, regions=(None, None)):
        self.soup, self.s, self.mode, self.W = soup, styler, mode, float(width)
        self.regions = regions
        self.nodes, self.overflow, self.texts = [], [], []
        self.wmap = {}
        self.order = 0
        body = soup.body or soup
        self._block(body, 0.0, self.W, None, (), None)

    # -- helpers
    def _region(self, el):
        hdr, ftr = self.regions
        for p in (el, *el.parents):
            if hdr is not None and p is hdr:
                return "header"
            if ftr is not None and p is ftr:
                return "footer"
        return "body"

    def _place(self, w, avail, x0, align):
        if align == "center":
            return x0 + (avail - w) / 2
        if align == "right":
            return x0 + avail - w
        return x0

    def _width(self, el, st, avail):
        w = px(st.get("width"), avail)
        if w is None and el.get("width"):
            w = px(el.get("width").rstrip(";"), avail)
        mw = px(st.get("max-width"), avail)
        if w is not None and mw is not None:
            w = min(w, mw)
        return w

    def _pct_chain(self, el, st, chain):
        """Track percentage width classes so nested 90%-of-90% can be explained."""
        cls = [c for c in (el.get("class") or []) if re.fullmatch(r"w-\d+", c)]
        if self.mode == "mobile" and cls and str(st.get("width", "")).endswith("%"):
            return chain + (cls[0],)
        return chain

    def _record(self, el, kind, x0, x1, chain, container, **kw):
        if self._region(el) != "body":
            return None
        self.order += 1
        n = Node(el=el, kind=kind, x0=x0, x1=x1, order=self.order, pct_chain=chain, container=container,
                 label=_label(el), **kw)
        self.nodes.append(n)
        return n

    def _draws(self, el, st, x0, w, inherited_bg, chain, container):
        """Record what this box draws; returns (new inherited bg, new container node)."""
        bg = _bg(st)
        x1 = x0 + w
        self.wmap[id(el)] = w
        if bg and not same_color(bg, inherited_bg) and w >= 40:
            kind = "button" if el.name == "a" or (el.find("a") is not None and w < 0.75 * self.W
                                                   and len(el.get_text(strip=True)) < 40 and el.find("img") is None
                                                   and el.find("table") is None) else "box"
            n = self._record(el, kind, x0, x1, chain, container, color=bg, radius=_radius(st))
            if n is not None and kind == "box":
                container = n
        for side in ("top", "bottom"):
            b = border_of(st.get(f"border-{side}"))
            if b and w >= 40 and not (border_of(st.get("border-left")) and border_of(st.get("border-right"))):
                self._record(el, "rule", x0, x1, chain, container, color=b[1], bw=b[0], side=side)
        return (bg or inherited_bg), container

    # -- walkers
    def _children(self, el, x0, avail, bg, chain, container, align):
        for ch in el.children:
            if isinstance(ch, Tag):
                self._element(ch, x0, avail, bg, chain, container, align)

    def _element(self, el, x0, avail, bg, chain, container, align):
        if el.name in SKIP_TAGS:
            return
        st = self.s.style(el, self.mode)
        if _hidden(st, self.mode):
            return
        if el.name == "table":
            self._table(el, st, x0, avail, bg, chain, container, align)
        elif el.name == "img":
            self._img(el, st, x0, avail, chain, container, align)
        elif el.name in ("tbody", "thead", "tfoot", "tr", "td", "th"):  # stray (malformed) — treat as block
            self._block(el, x0, avail, bg, chain, container, st=st, align=align)
        else:
            self._block(el, x0, avail, bg, chain, container, st=st, align=align)

    def _block(self, el, x0, avail, bg, chain, container, st=None, align=None):
        st = st if st is not None else self.s.style(el, self.mode)
        inline_level = el.name in ("a", "span", "b", "strong", "em", "i", "u", "sup", "sub", "font") and \
            st.get("display") not in ("block", "inline-block", "table")
        if inline_level:
            # an <a> button with padding + background draws a box roughly its text width; treat as button only
            if el.name == "a" and _bg(st):
                w = self._width(el, st, avail)
                if w is None:
                    pl, pr = px(st.get("padding-left")) or 0, px(st.get("padding-right")) or 0
                    w = min(avail, pl + pr + 0.55 * float(re.sub(r"[^\d.]", "", st.get("font-size", "16")) or 16)
                            * len(el.get_text(strip=True)))
                xx = self._place(w, avail, x0, align or st.get("text-align"))
                self._draws(el, st, xx, w, bg, chain, container)
            self._text(el, st, x0, avail, align)
            self._children(el, x0, avail, bg, chain, container, align)
            return
        ml, mr = px(st.get("margin-left"), avail), px(st.get("margin-right"), avail)
        w = self._width(el, st, avail)
        if w is None and el.name in ("a", "span") and st.get("display") == "inline-block" and _bg(st):
            # shrink-to-fit button: estimate the box from its label; only its position/alignment is compared
            pl, pr = px(st.get("padding-left")) or 0, px(st.get("padding-right")) or 0
            fs = px(st.get("font-size")) or 16
            w = min(avail, pl + pr + 0.55 * fs * len(el.get_text(" ", strip=True)))
            xx = self._place(w, avail, x0, align)
            n = self._record(el, "button", xx, xx + w, chain, container, color=_bg(st), radius=_radius(st), est=True)
            self._text(el, st, xx + pl, w - pl - pr, "center")
            self._children(el, xx + pl, w - pl - pr, _bg(st), chain, container, "center")
            return
        if w is not None and w > avail + 1 and self.mode == "mobile":
            self._overflow(el, w, avail)
        if w is None:
            w = avail - (ml or 0) - (mr or 0)
            xx = x0 + (ml or 0)
        else:
            auto = st.get("margin-left") == "auto" or st.get("margin-right") == "auto" or \
                re.search(r"\bauto\b", st.get("margin", ""))
            xx = self._place(w, avail, x0, "center" if auto else align if el.name in ("center",) else None) + (ml or 0 if not auto else 0)
        chain = self._pct_chain(el, st, chain)
        bg, container = self._draws(el, st, xx, w, bg, chain, container)
        pl, pr = px(st.get("padding-left"), w) or 0, px(st.get("padding-right"), w) or 0
        a = st.get("text-align") or el.get("align") or align
        if el.name == "center":
            a = "center"
        self._text(el, st, xx + pl, w - pl - pr, a)
        self._children(el, xx + pl, w - pl - pr, bg, chain, container, a)

    def _overflow(self, el, w, avail):
        if self._region(el) == "body":
            self.overflow.append((el, w, avail))

    def _table(self, el, st, x0, avail, bg, chain, container, align):
        w = self._width(el, st, avail)
        desk_w = px(_decls(el.get("style") or "").get("width", (None,))[0], avail) or px(el.get("width"), avail)
        if w is None:
            w = avail
        if self.mode == "mobile" and w > avail + 1:
            self._overflow(el, w, avail)
        a = (el.get("align") or "").lower()
        if a not in ("center", "left", "right"):
            a = align if align in ("center", "right") else "left"
        if st.get("float") in ("left", "right") and self.mode == "mobile" and w >= avail - 1:
            a = "left"
        xx = self._place(w, avail, x0, a)
        chain = self._pct_chain(el, st, chain)
        rows = list(self._rows(el))
        cells_all = [c for tr in rows for c in tr.find_all(["td", "th"], recursive=False)]
        if cells_all and all(_bg(self.s.style(c, self.mode)) for c in cells_all):
            st = {k: v for k, v in st.items() if not k.startswith("background")}  # every cell paints over it
        bg, container = self._draws(el, st, xx, w, bg, chain, container)
        for tr in rows:
            trst = self.s.style(tr, self.mode)
            if _hidden(trst, self.mode):
                continue
            rbg = _bg(trst) or bg
            cells = [c for c in tr.find_all(["td", "th"], recursive=False) if not _hidden(self.s.style(c, self.mode), self.mode)]
            self._cells(cells, xx, w, desk_w, rbg, chain, container)

    def _rows(self, table):
        for ch in table.children:
            if not isinstance(ch, Tag):
                continue
            if ch.name == "tr":
                yield ch
            elif ch.name in ("tbody", "thead", "tfoot"):
                yield from (r for r in ch.find_all("tr", recursive=False))

    def _cells(self, cells, x0, w, desk_w, bg, chain, container):
        if not cells:
            return
        sts = [self.s.style(c, self.mode) for c in cells]
        stacked = self.mode == "mobile" and all(s.get("display") == "block" for s in sts) and len(cells) > 1
        widths = []
        for c, s in zip(cells, sts):
            cw = None
            raw = s.get("width")
            if raw and raw.endswith("%"):
                cw = px(raw, w)
            elif raw or c.get("width"):
                v = px(raw) if raw else px(c.get("width"), w)
                if v is not None:
                    cw = v * (w / desk_w) if (self.mode == "mobile" and desk_w and len(cells) > 1 and not stacked) else v
            widths.append(cw)
        if stacked:
            widths = [w if cw is None else cw for cw in widths]
        else:
            known = sum(v for v in widths if v is not None)
            free = [i for i, v in enumerate(widths) if v is None]
            for i in free:
                widths[i] = max(0.0, (w - known) / len(free))
            if len(cells) == 1:
                widths[0] = min(widths[0], w) if self.mode == "mobile" and widths[0] > w + 1 else widths[0]
        xx = x0
        for c, s, cw in zip(cells, sts, widths):
            cx = x0 if stacked else xx
            cbg, ccont = self._draws(c, s, cx, cw, bg, chain, container)
            pl, pr = px(s.get("padding-left"), cw) or 0, px(s.get("padding-right"), cw) or 0
            a = s.get("text-align") or (c.get("align") or "").lower() or None
            self._text(c, s, cx + pl, cw - pl - pr, a)
            self._children(c, cx + pl, max(0.0, cw - pl - pr), cbg, chain, ccont, a)
            if not stacked:
                xx += cw

    def _img(self, el, st, x0, avail, chain, container, align):
        w = self._width(el, st, avail)
        if w is None:
            return
        if self.mode == "mobile" and w > avail + 1:
            mw = st.get("max-width")
            if mw and px(mw, avail) is not None:
                w = min(w, px(mw, avail))
            else:
                self._overflow(el, w, avail)
        auto = re.search(r"\bauto\b", st.get("margin", "") + st.get("margin-left", ""))
        xx = self._place(w, avail, x0, "center" if auto else align)
        if w >= 40:
            self._record(el, "image", xx, xx + w, chain, container, radius=_radius(st))

    def _text(self, el, st, x0, w, align):
        """Typography sample for leaf text blocks."""
        if el.name not in TEXT_TAGS or self._region(el) != "body":
            return
        if el.find(["p", "h1", "h2", "h3", "h4", "h5", "h6", "table", "li", "div", "td"]):
            return
        t = el.get_text(" ", strip=True)
        if len(t) < 3 or not re.search(r"[A-Za-z]", t):
            return
        if el.name in ("a", "span") and el.find_parent(["p", "h1", "h2", "h3", "h4", "h5", "h6", "li"]):
            return
        fs = lh = col = fw = None
        for p in (el, *el.parents):
            if not isinstance(p, Tag):
                break
            ps = self.s.style(p, self.mode)
            fs = fs or ps.get("font-size")
            lh = lh or ps.get("line-height")
            fw = fw or ps.get("font-weight")
            if col is None and ps.get("color"):
                col = norm_color(ps.get("color"))
            if fs and lh and col and fw:
                break
        # a single link spanning the whole block colours the text
        links = el.find_all("a")
        if len(links) == 1 and links[0].get_text(" ", strip=True) == t:
            lc = norm_color(self.s.style(links[0], self.mode).get("color"))
            col = lc or col
        band = None
        for p in (el, *el.parents):
            if isinstance(p, Tag) and self.wmap.get(id(p), 0) >= self.W - 2 and _bg(self.s.style(p, self.mode)):
                band = _bg(self.s.style(p, self.mode))
                break
        self.texts.append({"el": el, "text": t, "size": px(fs), "lh": px(lh), "color": col, "weight": fw, "band": band or "#ffffff",
                           "align": (st.get("text-align") or align or "left"), "x0": x0, "w": w})


# ----------------------------------------------------------------------------- analysis
def _desc(n):
    return f"{n.kind} {n.label!r}"


def _chain_note(n):
    pcts = [c for c in (n.pct_chain or ())]
    prod = 100.0
    for c in pcts:
        prod *= int(c[2:]) / 100
    if pcts and abs(prod - int(pcts[-1][2:])) > 1:
        return f" — nested width classes {' › '.join(pcts)} ≈ {prod:.0f}% of the viewport"
    return ""


def self_checks(desk, mob):
    """Desktop vs mobile consistency, no Figma needed. Returns (flags, warns)."""
    flags, warns = [], []
    dmap = {id(n.el): n for n in desk.nodes}
    pairs = [(dmap[id(m.el)], m) for m in mob.nodes if id(m.el) in dmap and dmap[id(m.el)].kind == m.kind
             and (m.kind != "rule" or dmap[id(m.el)].side == m.side)]
    # 1. dividers that line up on desktop but not on mobile (same colour, consecutive series)
    rules = [(d, m) for d, m in pairs if m.kind == "rule"]
    seen = set()
    for i, (d1, m1) in enumerate(rules):
        for d2, m2 in rules[i + 1:]:
            if not same_color(d1.color, d2.color):
                continue
            if abs(d1.x0 - d2.x0) <= 1 and abs(d1.x1 - d2.x1) <= 1 and \
                    (abs(m1.x0 - m2.x0) > 2 or abs(m1.x1 - m2.x1) > 2):
                key = (round(m1.x0), round(m1.x1), round(m2.x0), round(m2.x1))
                if key in seen:
                    continue
                seen.add(key)
                odd = m2 if m2.w < m1.w else m1
                flags.append(f"Dividers line up on desktop ({d1.span()}) but not on mobile: {m1.label!r} {m1.span()} vs "
                             f"{m2.label!r} {m2.span()}{_chain_note(odd)}")
    # 2. flush with its container on desktop, not on mobile
    for d, m in pairs:
        if m.kind not in ("rule", "box", "image") or d.container is None or m.container is None:
            continue
        dc, mc = d.container, m.container
        d_flush = abs(d.x0 - dc.x0) <= FLUSH and abs(d.x1 - dc.x1) <= FLUSH
        m_flush = abs(m.x0 - mc.x0) <= FLUSH and abs(m.x1 - mc.x1) <= FLUSH
        if d_flush and not m_flush and m.w < mc.w - 2:
            flags.append(f"{m.kind.capitalize()} {m.label!r} is full width of its {dc.color} card on desktop but "
                         f"{m.w / max(mc.w, 1) * 100:.0f}% of it on mobile ({m.span()} inside {mc.span()}){_chain_note(m)}")
    # 3. nested % classes on something drawn (only when not already explained above)
    explained = " ".join(flags)
    for d, m in pairs:
        note = _chain_note(m)
        if note and m.kind in ("rule", "box") and m.label not in explained:
            warns.append(f"{m.kind.capitalize()} {m.label!r} on mobile is {m.span()}{note} — confirm against the Figma mobile frame")
    # 4. overflow at 320
    seen = set()
    for el, w, avail in mob.overflow:
        lab = _label(el)
        if lab in seen:
            continue
        seen.add(lab)
        flags.append(f"Fixed {w:.0f}px <{el.name}> wider than its {avail:.0f}px mobile container — forces horizontal scroll / "
                     f"zoom-out at 320px ({lab!r}; add a w-100/w-90 or img-w-* class)")
    return flags, warns[:15]


def _figma_pages(paths):
    """Return {'desktop': analysis, 'mobile': analysis} from one or two Figma PDFs."""
    try:
        import fitz
        import parse_creative_pdf as pcp
    except Exception as e:  # pymupdf missing
        return None, f"Figma geometry skipped ({e}); pip install pymupdf"
    out = {}
    for p in paths:
        if not p or not os.path.exists(p):
            continue
        doc = fitz.open(p)
        for i, page in enumerate(doc):
            w = page.rect.width
            mode = "mobile" if w <= 480 else "desktop"
            if mode in out:
                continue
            a = pcp.analyze_page(page, i + 1)
            a["source"] = os.path.basename(p)
            out[mode] = a
    return out, None


def _figma_body(a):
    """Body y-range: below the first navy header band, above the last navy footer band."""
    bands = a["bands"]
    y0, y1 = 0.0, a["height"]
    if bands and bands[0]["color"] == "#003087" and bands[0]["y0"] <= 2:
        y0 = bands[0]["y1"]
    navy = [b for b in bands if b["color"] == "#003087" and b["y1"] >= a["height"] - 2]
    if navy:
        y1 = navy[-1]["y0"]
    return y0, y1


def _align_pairs(a_tokens, b_tokens):
    sm = SequenceMatcher(None, a_tokens, b_tokens, autojunk=False)
    pairs, a_only, b_only = [], [], []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            pairs += list(zip(range(i1, i2), range(j1, j2)))
        elif op == "replace" and (i2 - i1) == (j2 - j1):
            pairs += list(zip(range(i1, i2), range(j1, j2)))
        else:
            a_only += list(range(i1, i2))
            b_only += list(range(j1, j2))
    return pairs, a_only, b_only


def _ctoken(c):
    """Bucket a colour so sequences can be aligned."""
    if not c:
        return "?"
    r, g, b = (int(c[i:i + 2], 16) for i in (1, 3, 5))
    if min(r, g, b) > 235:
        return "white"
    if max(r, g, b) - min(r, g, b) < 18:
        return "grey" if max(r, g, b) > 120 else "dark"
    return c


def figma_checks(layouts, figma, texts_only=False):
    """Compare the layout model against Figma frames. Returns (flags, warns, info)."""
    flags, warns, info = [], [], []
    for mode in ("desktop", "mobile"):
        a = figma.get(mode)
        L = layouts[mode]
        if a is None:
            info.append(f"No Figma {mode} frame — {mode} geometry not compared")
            continue
        fw = a["width"]
        if abs(fw - L.W) > 1:
            info.append(f"Figma {mode} frame is {fw:.0f}px wide (expected {L.W:.0f})")
        by0, by1 = _figma_body(a)
        tol = TOL[mode]
        M = mode.upper()

        # --- dividers
        frules = [r for r in a["rules"] if by0 <= r["y"] <= by1]
        crules = [n for n in L.nodes if n.kind == "rule" and n.w >= 0.25 * L.W]
        if frules or crules:
            pairs, c_only, f_only = _align_pairs([_ctoken(n.color) for n in crules], [_ctoken(r["color"]) for r in frules])
            if len(frules) != len(crules):
                flags.append(f"[{M}] Figma draws {len(frules)} divider(s) in the body, the build draws {len(crules)}")
            for ci, fi in pairs:
                n, r = crules[ci], frules[fi]
                dx0, dx1 = n.x0 - r["x0"], n.x1 - r["x1"]
                fcard = _figma_container(a, r["y"], r["x0"], r["x1"])
                msg = None
                if abs(dx0) > tol or abs(dx1) > tol:
                    msg = (f"[{M}] Divider {n.label!r}: Figma {r['x0']:.0f}–{r['x1']:.0f} ({r['x1'] - r['x0']:.0f}px), "
                           f"build {n.span()}")
                if fcard and n.container is not None:
                    f_fl = abs(r["x0"] - fcard[0]) <= 2 and abs(r["x1"] - fcard[1]) <= 2
                    c_fl = abs(n.x0 - n.container.x0) <= FLUSH and abs(n.x1 - n.container.x1) <= FLUSH
                    if f_fl and not c_fl:
                        msg = (msg or f"[{M}] Divider {n.label!r}") + \
                              f" — Figma runs edge to edge of its card, the build stops {n.x0 - n.container.x0:.0f}px short each side"
                    elif c_fl and not f_fl:
                        msg = (msg or f"[{M}] Divider {n.label!r}") + " — the build runs edge to edge of its card, Figma is inset"
                if msg:
                    flags.append(msg + _chain_note(n))
                if not same_color(n.color, r["color"]):
                    warns.append(f"[{M}] Divider {n.label!r} colour {n.color} vs Figma {r['color']}")
            for ci in c_only:
                warns.append(f"[{M}] Build divider {crules[ci].label!r} {crules[ci].span()} has no Figma counterpart")
            for fi in f_only:
                warns.append(f"[{M}] Figma divider at y={frules[fi]['y']:.0f} ({frules[fi]['x0']:.0f}–{frules[fi]['x1']:.0f}) has no build counterpart")

        # --- background band each piece of copy sits on, top to bottom
        def fband(y):
            for c in a["cards"]:
                if c["x0"] <= 1 and c["x1"] >= fw - 1 and c["y0"] - 1 <= y <= c["y1"] + 1:
                    return c["color"]
            for b in a["bands"]:
                if b["y0"] - 1 <= y <= b["y1"] + 1:
                    return b["color"]
            return "#ffffff"
        flines = [l for l in a["lines"] if by0 <= l["y"] <= by1 and len(_squash(l["text"])) >= 3]
        f_tok = _merge_runs([(_ctoken(fband(l["y"] + l["size"] / 2)), l["text"]) for l in flines], key=lambda x: x[0])
        c_tok = _merge_runs([(_ctoken(t["band"]), t["text"]) for t in L.texts], key=lambda x: x[0])
        if f_tok and c_tok and [x[0] for x in f_tok] != [x[0] for x in c_tok]:
            flags.append(f"[{M}] Background bands top→bottom differ — Figma: "
                         + " › ".join(f"{c} (from “{t[:25]}”)" for c, t in f_tok) + "; build: "
                         + " › ".join(f"{c} (from “{t[:25]}”)" for c, t in c_tok))

        # --- cards / panels and buttons
        fcards = [c for c in a["cards"] + a.get("panels", []) if by0 <= c["y0"] <= by1 and c["color"] not in ("#000000",)
                  and not (c["x0"] <= 1 and c["x1"] >= fw - 1)]
        fbtn = [c for c in fcards if c["color"] != "#ffffff" and (c["x1"] - c["x0"]) < 0.75 * fw and c.get("h", 999) <= 80]
        fbox = [c for c in fcards if c not in fbtn]
        for kind, fl, cl in (("button", fbtn, [n for n in L.nodes if n.kind == "button"]),
                             ("card", fbox, _merge_stack([n for n in L.nodes if n.kind == "box"], L.W))):
            if not fl and not cl:
                continue
            pairs, c_only, f_only = _align_pairs([_ctoken(n.color) for n in cl], [_ctoken(c["color"]) for c in fl])
            if len(fl) != len(cl):
                warns.append(f"[{M}] Figma has {len(fl)} {kind}(s) in the body, the build draws {len(cl)}"
                             + (" (adjacent same-colour build boxes were merged into one card)" if kind == "card" else ""))
            for ci, fi in pairs:
                n, c = cl[ci], fl[fi]
                if n.est:  # shrink-to-fit button: its width is only estimated from the label
                    fcont = _figma_container(a, c["y0"] + 1, c["x0"], c["x1"], larger=True) or (0.0, fw)
                    f_full = (c["x1"] - c["x0"]) >= 0.85 * (fcont[1] - fcont[0])
                    if f_full:
                        flags.append(f"[{M}] Button {n.label!r} is full width in Figma ({c['x0']:.0f}–{c['x1']:.0f}) but "
                                     f"shrink-to-fit in the build — add the cta-mobile-full-width pattern")
                    elif abs(n.x0 - c["x0"]) > tol and abs((n.x0 + n.x1) / 2 - (c["x0"] + c["x1"]) / 2) > 2 * tol:
                        warns.append(f"[{M}] Button {n.label!r} starts at x={n.x0:.0f}, Figma x={c['x0']:.0f} "
                                     f"(the copy column around it is inset differently)" + _chain_note(n))
                    if not same_color(n.color, c["color"]):
                        flags.append(f"[{M}] Button {n.label!r} background {n.color} vs Figma {c['color']}")
                    continue
                if abs(n.x0 - c["x0"]) > tol or abs(n.x1 - c["x1"]) > tol:
                    (flags if kind == "button" or abs((n.x1 - n.x0) - (c["x1"] - c["x0"])) > 2 * tol else warns).append(
                        f"[{M}] {kind.capitalize()} {n.label!r}: Figma {c['x0']:.0f}–{c['x1']:.0f} ({c['x1'] - c['x0']:.0f}px), "
                        f"build {n.span()}" + _chain_note(n))
                if not same_color(n.color, c["color"]):
                    flags.append(f"[{M}] {kind.capitalize()} {n.label!r} background {n.color} vs Figma {c['color']}")
                if bool(c.get("curves")) != bool(n.radius) and kind == "card":
                    warns.append(f"[{M}] Card {n.label!r}: Figma corners {'rounded' if c.get('curves') else 'square'}, "
                                 f"build {'rounded' if n.radius else 'square'}")

        # --- images
        fimgs = [i for i in a["images"] if by0 <= i["y0"] <= by1 and i["w"] >= 40]
        cimgs = [n for n in L.nodes if n.kind == "image"]
        if fimgs and cimgs:
            pairs, _, _ = _align_pairs([_wtoken(n.w, L.W) for n in cimgs], [_wtoken(i["w"], fw) for i in fimgs])
            for ci, fi in pairs:
                n, i = cimgs[ci], fimgs[fi]
                if abs(n.w - i["w"]) > max(tol, 0.04 * i["w"]):
                    warns.append(f"[{M}] Image {n.label!r}: Figma {i['w']:.0f}px wide, build {n.w:.0f}px")
            if len(fimgs) != len(cimgs):
                info.append(f"[{M}] raster images: Figma {len(fimgs)}, build {len(cimgs)} (Figma vector icons aren't counted)")

        # --- typography
        tf, tw = _type_checks(L, a, by0, by1, M, tol)
        flags += tf
        warns += tw
        m, n = _type_checks.last
        info.append(f"[{M}] typography: {m} of {n} body text blocks matched to a Figma line and compared "
                    f"(size, line-height, colour, alignment)")
    return flags, warns, info


def _wtoken(w, W):
    return round(w / W * 10)


def _merge_runs(tokens, key=lambda x: x):
    out = []
    for t in tokens:
        if not out or key(out[-1]) != key(t):
            out.append(t)
    return out


def _merge_stack(boxes, W):
    """Consecutive same-colour, same-extent boxes stacked vertically read as one card (full-width bands excluded,
    but a band between two boxes breaks the stack)."""
    out, last, broken = [], None, False
    for n in boxes:
        if n.w >= W - 2:
            broken = True
            continue
        if last is not None and not broken and same_color(last.color, n.color) and \
                abs(last.x0 - n.x0) <= 1 and abs(last.x1 - n.x1) <= 1:
            continue  # same card continuing (stacked sibling or nested same-colour box)
        out.append(n)
        last, broken = n, False
    return out


def _figma_container(a, y, x0, x1, larger=False):
    best = None
    for c in a["cards"] + a.get("panels", []):
        if c["color"] == "#000000" or (larger and (c["x1"] - c["x0"]) <= (x1 - x0) + 4):
            continue
        if c["y0"] - 2 <= y <= c["y1"] + 2 and c["x0"] - 2 <= x0 and x1 <= c["x1"] + 2:
            if best is None or (c["x1"] - c["x0"]) < (best[1] - best[0]):
                best = (c["x0"], c["x1"])
    if best is None:
        for b in a["bands"]:
            if b["y0"] - 2 <= y <= b["y1"] + 2:
                return (0.0, a["width"])
    return best


def _squash(t):
    import unicodedata
    t = unicodedata.normalize("NFKC", t or "").lower()
    t = t.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"[\W_]+", "", t)


def _type_checks(L, a, by0, by1, M, tol=6.0):
    flags, warns = [], []
    lines = [l for l in a["lines"] if by0 <= l["y"] <= by1 and len(_squash(l["text"])) >= 4]
    sq = [_squash(l["text"]) for l in lines]
    j = 0
    misses = matched = 0
    for t in L.texts:
        st = _squash(t["text"])
        if len(st) < 4:
            continue
        hit = None
        for k in range(j, len(lines)):
            if st.startswith(sq[k]) or (len(st) >= 8 and sq[k].startswith(st)):
                hit = k
                break
        if hit is None:
            misses += 1
            continue
        j = hit + 1
        f = lines[hit]
        lab = t["text"][:40]
        # later Figma lines of the same block (wrapped copy) must be the same size as the build's block
        k = hit + 1
        while k < len(lines) and sq[k] and sq[k] in st and k - hit < 12:
            if t["size"] and lines[k]["size"] and abs(lines[k]["size"] - t["size"]) >= 1 and abs(lines[k]["size"] - f["size"]) >= 1:
                warns.append(f"[{M}] Figma sets “{lines[k]['text'][:30]}” at {lines[k]['size']:g}px but the rest of "
                             f"“{lab}” at {f['size']:g}px; the build codes the whole block at {t['size']:g}px — confirm with design")
            k += 1
        j = max(j, k)
        if t["size"] and f["size"] and abs(t["size"] - f["size"]) >= 1:
            flags.append(f"[{M}] Font size “{lab}”: Figma {f['size']:g}px, build {t['size']:g}px")
        if f.get("line_height") and t["lh"] and abs(t["lh"] - f["line_height"]) >= 2:
            warns.append(f"[{M}] Line height “{lab}”: Figma {f['line_height']:g}px, build {t['lh']:g}px")
        if f.get("color") and t["color"] and not same_color(f["color"], t["color"]):
            flags.append(f"[{M}] Text colour “{lab}”: Figma {f['color']}, build {t['color']}")
        # alignment: place the Figma line inside the build's own text container
        ca = {"start": "left", "justify": "left", "middle": "center"}.get(t["align"], t["align"] or "left")
        l_in, r_in = f["x0"] - t["x0"], (t["x0"] + t["w"]) - f["x1"]
        if min(l_in, r_in) >= -tol:
            if abs(l_in - r_in) <= 8 and l_in > 6:
                fa = "center"
            elif l_in <= tol:
                fa = "left"
            elif r_in <= tol:
                fa = "right"
            else:
                fa = None
            if fa and fa != ca and ca in ("left", "center", "right"):
                warns.append(f"[{M}] Alignment “{lab}”: Figma looks {fa}-aligned (line at {f['x0']:.0f}–{f['x1']:.0f} in a "
                             f"{t['x0']:.0f}–{t['x0'] + t['w']:.0f} column), build is {ca}")
            elif fa == "left" and ca == "left" and abs(l_in) > tol:
                warns.append(f"[{M}] Left edge “{lab}”: Figma x={f['x0']:.0f}, build x={t['x0']:.0f}")
        matched += 1
    _type_checks.last = (matched, len(L.texts))
    return flags, warns


# ----------------------------------------------------------------------------- entry
def analyze(soup, css, regions, figma_paths):
    """Run everything. Returns dict(status, details, layouts)."""
    styler = Styler(css)
    desk = Layout(soup, styler, "desktop", DESKTOP_W, regions)
    mob = Layout(soup, styler, "mobile", MOBILE_W, regions)
    flags, warns = self_checks(desk, mob)
    info = [f"Desktop model: {sum(n.kind == 'rule' for n in desk.nodes)} dividers, {sum(n.kind == 'box' for n in desk.nodes)} "
            f"boxes, {sum(n.kind == 'button' for n in desk.nodes)} buttons, {sum(n.kind == 'image' for n in desk.nodes)} images "
            f"· mobile (320px): {sum(n.kind == 'rule' for n in mob.nodes)} / {sum(n.kind == 'box' for n in mob.nodes)} / "
            f"{sum(n.kind == 'button' for n in mob.nodes)} / {sum(n.kind == 'image' for n in mob.nodes)}"]
    figma, err = _figma_pages(figma_paths) if any(figma_paths) else ({}, "No Figma PDF supplied — Figma geometry not compared")
    if err:
        info.append(err)
    if figma:
        f2, w2, i2 = figma_checks({"desktop": desk, "mobile": mob}, figma)
        flags += f2
        warns += w2
        info += i2
        info.append("Figma frames: " + ", ".join(f"{m} = {a['source']} ({a['width']:.0f}px)" for m, a in figma.items()))
    info.append("Heights and vertical spacing are not modelled — compare them in the figma_compare.py slices")
    status = "FLAG" if flags else ("WARN" if warns else ("PASS" if figma else "MANUAL"))
    inventory = {m: [{"kind": n.kind, "label": n.label, "x0": round(n.x0, 1), "x1": round(n.x1, 1), "color": n.color,
                      "classes": list(n.pct_chain or ())} for n in L.nodes]
                 for m, L in (("desktop", desk), ("mobile", mob))}
    return {"status": status, "flags": _dedupe(flags), "warns": _dedupe(warns), "info": info, "inventory": inventory}


def _dedupe(xs):
    seen, out = set(), []
    for x in xs:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out
