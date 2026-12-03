"""Shared drawing kit for the QC report charts.

All charts use the same canvas, palette, header spacing and saving routine so the
"table + bar" look stays consistent across chart types and batches.

Design rules (mirrors references/report-charts.md):
- no in-image title: the document supplies the figure name above the image
- header row keeps a visible gap above the first data row
- numeric columns are right aligned and sit next to the bar end, not on the axis edge
- data text is always ink; colour is reserved for the comparison dimension
"""
from __future__ import annotations

import math

# ---------- palette (单色系深海蓝阶 + 冷静蓝灰骨架) ----------
DARK, MID, PALE = "#1B4A6F", "#4789B6", "#8ABBD9"
LIGHT_BLUE, ICE_BLUE, SLATE_TOTAL = "#9EC5DF", "#DCE7F0", "#5E7C93"
INK, MUTED, HEADER = "#1E3245", "#5F7183", "#5F7183"
GRID, SEP, AXIS = "#EAF0F5", "#D4DDE6", "#C6D3DE"
ACCENT = "#5F7183"          # 未达100%/尚未接种提示文字（配合冰蓝底条 #DCE7F0）
SITE_BLUE, SITE_ORANGE = "#1B4A6F", "#6FA9D1"   # 保留变量名兼容外部引用，次现场改用天蓝 #6FA9D1
SITE_DEFAULT = {"示例中心甲": "#1B4A6F", "示例中心乙": "#6FA9D1"}
DOSE_BAR = {1: DARK, 2: MID, 3: PALE}
DOSE_TXT = {1: DARK, 2: MID, 3: "#5A9AC4"}

# ---------- canvas options ----------
CHART_OPTS = {
    "figw": 13.4,
    "row_h": 0.44,
    "row_h_wide": 0.52,
    "row_h_compare": 0.62,
    "header_gap": 1.12,      # header y (negative), bigger gap -> header further from data
    "header_gap_narrow": 1.35,
    "font_header": 11.5,
    "font_label": 12.5,
    "font_value": 11.5,
    "font_small": 9.5,
    "bar_h": 0.56,
    "bar_h_compare": 0.26,
    "offset_compare": 0.13,
    "dpi": 170,
    "doc_width_px": 810,
}


def canvas(plt, nrows, row_h=None, hy=None, figw=None, xmax=100, top_pad=0.28, bottom_pad=0.55):
    """Return (fig, ax, hy, row0=0). y axis is inverted; row i sits at y=i."""
    row_h = row_h or CHART_OPTS["row_h"]
    hy = CHART_OPTS["header_gap"] if hy is None else hy
    figw = figw or CHART_OPTS["figw"]
    top_gap = -hy + top_pad
    figh = max(2.0, (nrows + bottom_pad + top_gap) * row_h)
    fig, ax = plt.subplots(figsize=(figw, figh))
    fig.subplots_adjust(left=0.010, right=0.990, top=0.990, bottom=0.02)
    ax.set_xlim(0, xmax)
    ax.set_ylim(nrows + bottom_pad, -top_gap)
    ax.axis("off")
    return fig, ax, hy, 0


def blended(ax, plt):
    """x in axes fraction, y in data coordinates (for right-hand value columns)."""
    from matplotlib.transforms import blended_transform_factory
    return blended_transform_factory(ax.transAxes, ax.transData)


def header(ax, items, hy, tr=None):
    """items: (x, text, ha) in data coords, or (x_frac, text, ha, 'axes') in axes coords."""
    for item in items:
        if len(item) == 4 and item[3] == "axes":
            x, text, ha, _ = item
            kw = {"transform": tr}
        else:
            x, text, ha = item
            kw = {}
        ax.text(x, hy, text, ha=ha, va="center",
                fontsize=CHART_OPTS["font_header"], color=HEADER, fontweight="bold", **kw)


def ticks(vmax):
    from matplotlib.ticker import MaxNLocator
    values = MaxNLocator(nbins=4, integer=True, steps=[1, 2, 5, 10]).tick_values(0, max(1, vmax))
    return [int(t) for t in values if 0 <= t <= max(1, vmax)]


def grid(ax, bl, br, vmax, y_top, y_bottom, top_offset=0.22, percent=False):
    """Dashed vertical grid plus axis numbers below the last row."""
    scale = (br - bl) / max(1, vmax)
    marks = [0, 25, 50, 75, 100] if percent else ticks(vmax)
    for t in marks:
        x = bl + t * scale
        ax.vlines(x, y_top, y_bottom, color=GRID, linewidth=1, linestyle=(0, (4, 4)), zorder=1)
        ax.text(x, y_bottom + top_offset, f"{t}%" if percent else str(t),
                ha="center", va="top", fontsize=10, color=MUTED)
    return scale


def bar(ax, y, value, scale, bl, color, height=None, label=True, label_fs=None):
    height = height or CHART_OPTS["bar_h"]
    label_fs = label_fs or CHART_OPTS["font_value"]
    if value and value > 0:
        ax.barh(y, value * scale, left=bl, height=height, color=color, edgecolor="none", zorder=3)
        if label:
            ax.text(bl + value * scale + 0.8, y, str(value), va="center", ha="left",
                    fontsize=label_fs, color=INK, fontweight="bold")
    elif label:
        ax.text(bl + 0.8, y, "0", va="center", ha="left",
                fontsize=label_fs, color=MUTED)


def save(fig, path, plt, dpi=None):
    """Save, trim surrounding white space, return absolute pixel size."""
    dpi = dpi or CHART_OPTS["dpi"]
    fig.savefig(path, dpi=dpi, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    try:
        from PIL import Image, ImageChops
        im = Image.open(path).convert("RGB")
        bbox = ImageChops.difference(im, Image.new("RGB", im.size, (255, 255, 255))).getbbox()
        if bbox:
            pad = 8
            im.crop((max(0, bbox[0] - pad), max(0, bbox[1] - pad),
                     min(im.width, bbox[2] + pad), min(im.height, bbox[3] + pad))).save(path)
        return Image.open(path).size
    except ImportError:  # PIL missing: keep untrimmed image rather than fail the build
        return None


def display_scale(width):
    if not width:
        return None
    return round(CHART_OPTS["doc_width_px"] / width, 3)


def pct(n, N):
    return None if not N else round(100 * n / N, 2)
