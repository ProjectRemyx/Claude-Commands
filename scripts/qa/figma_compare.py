#!/usr/bin/env python3
"""
figma_compare.py — side-by-side Figma vs. client screenshot slices for the /qa-email 1:1 visual pass.

  python figma_compare.py --figma "<desktop.pdf>" --figma "<mobile.pdf>" --screens qa/screens --out qa/.work/compare
  python figma_compare.py --figma "<both-frames.pdf>" --screen "qa/screens/iOS 26 - iPhone 17 Pro Mail.jpg" --out ...

Why: reading a whole 8,000px-tall screenshot at once downsamples it so much that 1px rules, 10px insets,
and small size changes disappear. This script finds the email inside each screenshot (by its navy header
bar), scales the matching Figma frame to the same width, lines the two up top-to-bottom with dynamic time
warping on row colour profiles (so reflowed copy doesn't throw the alignment off), and writes numbered
slices: Figma on the LEFT, client on the RIGHT, same scale, with a red guide where the two frames' left/right
email edges are. Read every slice at full resolution.

Default screenshots (when --screens is a folder): the light-mode iOS Mail, Android Gmail and one desktop
client that renders web fonts (Apple Mail), falling back to whatever is there. Dark-mode shots are skipped:
Gmail/Outlook invert them, so they can't be compared against Figma.

Needs: pymupdf, pillow, numpy.
"""
import argparse, glob, os, re, sys

try:
    import fitz
    import numpy as np
    from PIL import Image, ImageDraw
except ImportError as e:
    sys.exit(f"figma_compare needs pymupdf, pillow and numpy ({e})")

NAVY = np.array([0, 48, 135])
MOBILE_HINT = re.compile(r"iphone|ipad|android|pixel|galaxy|ios|mobile", re.I)
DARK_HINT = re.compile(r"dark", re.I)
SLICE_FIGMA_PX = 360        # slice height in Figma CSS px (desktop); mobile uses the same in mobile px
MAX_OUT_W = 1500


def figma_frames(paths, zoom=3):
    """{'desktop': PIL image @1x css px * zoom, 'mobile': ...}"""
    out = {}
    for p in paths:
        doc = fitz.open(p)
        for page in doc:
            mode = "mobile" if page.rect.width <= 480 else "desktop"
            if mode in out:
                continue
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            out[mode] = (img, page.rect.width)
    return out


def find_email(img):
    """Locate the email by its navy header bar: returns (x0, x1, y_top) in screenshot px, or None."""
    a = np.asarray(img.convert("RGB")).astype(np.int16)
    h, w, _ = a.shape
    navy = (np.abs(a - NAVY).sum(axis=2) < 60)
    for y in range(0, min(h, 4000)):
        row = navy[y]
        if row.sum() < 0.3 * w:
            continue
        xs = np.flatnonzero(row)
        # longest contiguous run
        breaks = np.flatnonzero(np.diff(xs) > 3)
        starts = np.r_[xs[0], xs[breaks + 1]]
        ends = np.r_[xs[breaks], xs[-1]]
        k = int(np.argmax(ends - starts))
        x0, x1 = int(starts[k]), int(ends[k]) + 1
        if x1 - x0 >= 0.3 * w:
            # make sure it's a bar (several rows tall), not a line
            if navy[min(h - 1, y + 6), x0 + (x1 - x0) // 2]:
                return x0, x1, y
    return None


def profile(img, step):
    a = np.asarray(img.convert("RGB")).astype(np.float32)
    rows = a.mean(axis=1)                      # h x 3 mean colour
    dark = (a.min(axis=2) < 140).mean(axis=1)  # ink coverage per row (text / rules)
    f = np.concatenate([rows / 255.0, dark[:, None] * 2.0], axis=1)
    n = len(f) // step
    return f[: n * step].reshape(n, step, -1).mean(axis=1)


def dtw_path(A, B, band=0.25):
    """Monotonic alignment of row profiles A (figma) and B (client). Returns index map figma_row -> client_row."""
    n, m = len(A), len(B)
    INF = 1e18
    D = np.full((n + 1, m + 1), INF)
    D[0, 0] = 0
    win = int(max(abs(n - m), band * max(n, m))) + 5
    for i in range(1, n + 1):
        c = int(i * m / n)
        lo, hi = max(1, c - win), min(m, c + win)
        cost = np.abs(B[lo - 1:hi] - A[i - 1]).sum(axis=1)
        prev = np.minimum(np.minimum(D[i - 1, lo - 1:hi], D[i - 1, lo:hi + 1]), np.full(hi - lo + 1, INF))
        row = np.empty(hi - lo + 1)
        acc = INF
        for j in range(hi - lo + 1):  # D[i, j] = cost + min(D[i-1,j-1], D[i-1,j], D[i,j-1])
            best = min(prev[j], D[i - 1, lo - 1 + j], acc)
            acc = cost[j] + best
            row[j] = acc
        D[i, lo:hi + 1] = row
    # backtrack
    i, j = n, int(np.argmin(D[n, 1:])) + 1
    mp = {}
    while i > 0 and j > 0:
        mp.setdefault(i - 1, j - 1)
        opts = [(D[i - 1, j - 1], i - 1, j - 1), (D[i - 1, j], i - 1, j), (D[i, j - 1], i, j - 1)]
        _, i, j = min(opts, key=lambda t: t[0])
    return np.array([mp.get(k, 0) for k in range(n)])


def pick_screens(folder):
    files = sorted(glob.glob(os.path.join(folder, "*.png")) + glob.glob(os.path.join(folder, "*.jpg")) +
                   glob.glob(os.path.join(folder, "*.jpeg")))
    files = [f for f in files if not DARK_HINT.search(os.path.basename(f)) and not re.search(r"sfmc-|\bAI\b", os.path.basename(f))]

    def first(pat, mobile):
        for f in files:
            b = os.path.basename(f)
            if re.search(pat, b, re.I) and bool(MOBILE_HINT.search(b)) == mobile:
                return f
    chosen = [first(r"iphone se.*mail", True) or first(r"iphone.*mail|ios.*mail", True), first(r"(android|pixel|galaxy).*gmail", True),
              first(r"mac.*mail|apple mail", False) or first(r"gmail", False)]
    chosen = [c for c in chosen if c]
    return chosen or files[:3]


DEVICES = [  # CSS viewport widths, most specific first
    (r"iphone se", 375), (r"iphone 1[2-4] pro max|iphone 1[34] plus|13 pro max", 428), (r"iphone 1[2-4]|iphone 1[2-4] pro", 390),
    (r"iphone 1[56] pro max|iphone 1[56] plus", 430), (r"iphone 17 pro max", 440), (r"iphone 1[67] pro", 402),
    (r"iphone 17", 402), (r"iphone 1[56]", 393), (r"iphone air", 420), (r"pixel 8 pro|pixel 9 pro", 412),
    (r"pixel", 412), (r"galaxy s2[3-5] ultra", 384), (r"galaxy", 360),
]


def device_width(name):
    for pat, w in DEVICES:
        if re.search(pat, name, re.I):
            return w
    return None


def compare(figma_img, figma_w, shot_path, out_dir, tag):
    mode = tag
    shot = Image.open(shot_path).convert("RGB")
    loc = find_email(shot)
    if loc is None:
        return None, f"{os.path.basename(shot_path)}: couldn't find the navy header bar — compare by hand"
    x0, x1, ytop = loc
    email = shot.crop((x0, ytop, x1, shot.height))
    # Figma: start at its own navy header
    floc = find_email(figma_img)
    if floc is None:
        return None, "Figma frame has no navy header bar at the top — compare by hand"
    fx0, fx1, fy = floc
    fig = figma_img.crop((fx0, fy, fx1, figma_img.height))
    fzoom = figma_img.width / figma_w                       # Figma raster px per CSS px
    # Calibrate on the header bar's height (fixed px in the code), not on width: phones render the email at their
    # own viewport (375–440px), not Figma's 320, so matching widths would shrink every fixed-size font and icon.
    dev = device_width(os.path.basename(shot_path))
    if mode == "desktop":
        css_px = email.width / 640.0                        # the desktop email is a fixed 640px table
        how = "email = 640px"
    elif dev:
        css_px = shot.width / dev                           # screenshot spans the whole device viewport
        how = f"device viewport {dev}px"
    else:
        css_px = email.width / figma_w
        how = "unknown device — scaled to the Figma width (fixed sizes NOT comparable)"
    scale = css_px / fzoom
    fig = fig.resize((max(1, int(fig.width * scale)), max(1, int(fig.height * scale))), Image.LANCZOS)
    viewport = email.width / css_px
    step = max(2, int(round(css_px * 2)))
    A, B = profile(fig, step), profile(email, step)
    mp = dtw_path(A, B)
    slice_h = SLICE_FIGMA_PX * css_px
    n = int(np.ceil(fig.height / slice_h))
    os.makedirs(out_dir, exist_ok=True)
    paths = []
    for k in range(n):
        fa, fb = int(k * slice_h), int(min(fig.height, (k + 1) * slice_h))
        ia, ib = min(len(mp) - 1, fa // step), min(len(mp) - 1, max(0, fb // step - 1))
        ca, cb = int(mp[ia] * step), int(min(email.height, (mp[ib] + 1) * step))
        if k == n - 1:
            cb = email.height
        left, right = fig.crop((0, fa, fig.width, fb)), email.crop((0, ca, email.width, max(ca + 1, cb)))
        gap, pad = 24, 30
        H = max(left.height, right.height) + pad
        canvas = Image.new("RGB", (left.width + right.width + gap, H), (255, 255, 255))
        canvas.paste(left, (0, pad))
        canvas.paste(right, (left.width + gap, pad))
        d = ImageDraw.Draw(canvas)
        d.rectangle([left.width, 0, left.width + gap - 1, H], fill=(230, 230, 230))
        d.text((6, 6), f"FIGMA {tag}  slice {k + 1}/{n}", fill=(200, 0, 0))
        d.text((left.width + gap + 6, 6), f"{os.path.basename(shot_path)[:60]}", fill=(200, 0, 0))
        for xx in (0, left.width - 1):
            d.line([xx, pad, xx, H], fill=(255, 0, 0), width=1)
        for xx in (left.width + gap, left.width + gap + right.width - 1):
            d.line([xx, pad, xx, H], fill=(255, 0, 0), width=1)
        if canvas.width > MAX_OUT_W:
            r = MAX_OUT_W / canvas.width
            canvas = canvas.resize((MAX_OUT_W, int(canvas.height * r)), Image.LANCZOS)
        name = re.sub(r"[^\w-]+", "_", os.path.splitext(os.path.basename(shot_path))[0])[:50]
        p = os.path.join(out_dir, f"{tag}_{name}_{k + 1:02d}.png")
        canvas.save(p)
        paths.append(p)
    ratio = email.height / fig.height
    note = (f"{os.path.basename(shot_path)}: {n} slices · scale from {how}; email ≈ {viewport:.0f}px wide vs Figma "
            f"{figma_w:.0f}px · client email is {ratio * 100:.0f}% of the Figma height")
    if abs(ratio - 1) > 0.08 and abs(viewport - figma_w) < 30:
        note += " — total height differs by more than 8%: look for spacing/size drift"
    elif abs(viewport - figma_w) >= 30:
        note += " — wider viewport than Figma, so fluid (w-90/w-100) parts are wider and copy wraps less; judge fixed sizes, not height"
    return paths, note


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--figma", action="append", required=True)
    ap.add_argument("--screens", help="folder of client screenshots (picks iOS Mail, Android Gmail, Apple Mail light)")
    ap.add_argument("--screen", action="append", help="explicit screenshot(s)")
    ap.add_argument("--out", default="qa/.work/compare")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    frames = figma_frames(a.figma)
    shots = (a.screen or []) + (pick_screens(a.screens) if a.screens else [])
    if not shots:
        sys.exit("No screenshots given")
    for s in shots:
        mode = "mobile" if MOBILE_HINT.search(os.path.basename(s)) else "desktop"
        if mode not in frames:
            print(f"SKIP {os.path.basename(s)}: no Figma {mode} frame")
            continue
        img, fw = frames[mode]
        paths, note = compare(img, fw, s, a.out, mode)
        print(note)
        for p in paths or []:
            print("  ", p)


if __name__ == "__main__":
    main()
