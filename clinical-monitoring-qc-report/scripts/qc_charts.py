"""Charts consume only summary.json facts; no source re-counting.

Every chart uses qc_chartkit so the canvas, header gap, colours and trimming stay
consistent. No chart draws its own title: the report puts "图N 名称" above the
image and an interpretation sentence below it.
"""
from pathlib import Path
import hashlib
import json
import math
import re
import textwrap

import qc_chartkit as ck

BLUE, ORANGE, GRAY = ck.SITE_BLUE, ck.SITE_ORANGE, ck.SLATE_TOTAL
# 单色系深海蓝阶（按占比由深到浅，整篇报告统一色系、零杂色）
PALETTE = ["#1B4A6F", "#367AA6", "#5A9AC4", "#88B8D5", "#BBD4E6",
           "#2D638E", "#6FA9D1", "#9EC5DF", "#C6D3DE"]
# 问题程度固定配色：同源深海蓝阶（深=重、浅=轻），与右侧类别环形图协调统一
SEVERITY_COLORS = {"严重": "#1B4A6F", "中度": "#4789B6", "轻微": "#9EC5DF", "建议": "#C6D3DE"}
_EXTRA_SITE_COLORS = ["#367AA6", "#5E7C93", "#9EC5DF", "#2D638E", "#88B8D5"]


def _is_dark_hex(hex_color):
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return (0.299 * r + 0.587 * g + 0.114 * b) < 155


def mono_pie_colors(positive):
    """Assign smooth monochrome navy-to-light-blue shades ordered by slice rank."""
    n = len(positive)
    if n <= 2:
        seq = ["#1B4A6F", "#7EB4D7"]
    elif n == 3:
        seq = ["#1B4A6F", "#4789B6", "#8ABBD9"]
    elif n == 4:
        seq = ["#1B4A6F", "#367AA6", "#5A9AC4", "#88B8D5"]
    else:
        seq = ["#1B4A6F", "#2D638E", "#3F80AE", "#5A9AC4", "#7EB4D7", "#9EC5DF", "#BBD4E6", "#D4E3EE"]
    colors = {}
    for i, (k, _) in enumerate(positive):
        colors[k] = "#C6D3DE" if k == "其余类别（合计）" else seq[i % len(seq)]
    return colors


def site_palette(sites, configured=None):
    """Stable project colours in the unified navy-blue family; new names stay cohesive."""
    colors = dict(ck.SITE_DEFAULT)
    colors.update(configured or {})
    extra_idx = 0
    for site in sorted(sites):
        if site not in colors:
            colors[site] = _EXTRA_SITE_COLORS[extra_idx % len(_EXTRA_SITE_COLORS)]
            extra_idx += 1
    return {site: colors[site] for site in sites}


def enrollment_by_age(rows):
    """Combine trial parts only for the site/age presentation; require complete plans."""
    ages = {}
    for row in rows:
        ages.setdefault(row["age"], []).append(row)
    result = []
    for age, items in ages.items():
        actual = sum(r["enrolled"] for r in items)
        planned = sum(r["planned"] for r in items) if all(r["planned"] is not None for r in items) else None
        result.append({"age": age, "enrolled": actual, "planned": planned,
                       "remaining": max(planned - actual, 0) if planned is not None else None})
    order = {"6岁": 0, "18～24月龄": 1, "2月龄": 2, "3月龄": 3}
    return sorted(result, key=lambda r: (order.get(r["age"], 99), r["age"]))


def group_label(g):
    return "第二部分" if g == "第二部分2月龄" else g


def _group_key(g):
    m = re.fullmatch(r"(\d+)([A-Z])", g or "")
    return (0, int(m.group(1)), m.group(2)) if m else (1, 99, g or "")


def _sites_word(n):
    return {1: "单现场", 2: "两现场", 3: "三现场"}.get(n, "各现场")


def _site_word(site):
    """Avoid “XX现场现场问题…”. """
    return "" if site.endswith("现场") else "现场"


# ---------- 接种进度（表头列 + 横条 + 右列人数） ----------
def vaccination_progress_chart(plt, site, rows, partial, site_colors=None):
    ordered = sorted(rows, key=lambda r: (_group_key(r["group"]), int(r["dose"])))
    nrows = len(ordered)
    fig, ax, hy, row0 = ck.canvas(plt, nrows, row_h=ck.CHART_OPTS["row_h_wide"], hy=-1.12)
    gx, dx, bl, br, fx1, fx2 = 0, 11, 20, 76, 87, 97
    ck.header(ax, [(gx, "组别", "left"), (dx, "剂次", "left"), (bl, "接种率", "left"),
                   (fx1, "已接种/应接种", "right"), (fx2, "尚未接种", "right")], hy)
    yb = nrows + 0.10
    scale = ck.grid(ax, bl, br, 100, -0.40, yb, top_offset=0.24, percent=True)
    seen = set()
    for i, r in enumerate(ordered):
        y = i
        d, g = int(r["dose"]), r["group"]
        if g not in seen:
            ax.text(gx, y + 0.02, group_label(g), ha="left", va="center", fontsize=12, color=ck.INK)
            if i > 0:
                ax.hlines(y - 0.5, 0, 97, color=ck.SEP, linewidth=1, linestyle=(0, (5, 5)), zorder=2)
        seen.add(g)
        ax.text(dx, y + 0.02, f"第{d}剂", ha="left", va="center", fontsize=11,
                color=ck.DOSE_TXT.get(d, ck.MID), fontweight="bold")
        w = max(r["pct"], 0) * scale
        if r["pct"] < 100:
            ax.barh(y, 100 * scale, left=bl, height=0.40, color=ck.ICE_BLUE, edgecolor="none", zorder=2)
        ax.barh(y, w, left=bl, height=0.40, color=ck.DOSE_BAR.get(d, ck.MID), edgecolor="none", zorder=3)
        ax.text(bl + w + 0.8, y, f'{r["pct"]:.2f}%', va="center", ha="left", fontsize=9.5,
                color=ck.INK, fontweight="bold" if r["pct"] < 100 else "normal")
        ax.text(fx1, y, f'{r["n"]}/{r["N"]}', va="center", ha="right", fontsize=9.5, color=ck.INK)
        ax.text(fx2, y, str(r["remaining"]), va="center", ha="right", fontsize=9.5,
                color=ck.ACCENT if r["remaining"] else ck.MUTED,
                fontweight="bold" if r["remaining"] else "normal")
    if partial:
        ax.text(0, nrows + 0.42, "仅展示已核实可绘制的组别和剂次", fontsize=9.5, color=ck.MUTED)
    return fig


# ---------- 现场级指标：现场 | 横条 | 例数/接种人数 | 发生率 ----------
def dash_site_metric(plt, rows, bar_header, right_header, show_n, pct_header="发生率"):
    """rows=[{site, events(条=例次或人数), n, N, pct}]"""
    fig, ax, hy, row0 = ck.canvas(plt, len(rows), row_h=ck.CHART_OPTS["row_h_wide"], hy=-1.35)
    bl, br = 10, 46
    tr = ck.blended(ax, plt)
    ck.header(ax, [(0, "现场", "left"), (0.58, right_header, "left", "axes"),
                   (0.70, pct_header, "left", "axes")], hy, tr=tr)
    vmax = max([r["events"] or 0 for r in rows] + [1])
    scale = ck.grid(ax, bl, br, vmax, -0.34, len(rows) + 0.10)
    for i, r in enumerate(rows):
        y = i
        if i > 0:
            ax.hlines(y - 0.5, 0, 78, color=ck.SEP, linewidth=1, linestyle=(0, (5, 5)), zorder=2)
        ax.text(0, y, r["site"], ha="left", va="center", fontsize=12.5, color=ck.INK, fontweight="bold")
        ck.bar(ax, y, r["events"], scale, bl, ck.DARK)
        frac = f'{r["n"]}/{r["N"]}' if show_n else f'{r["events"]}/{r["N"]}'
        ax.text(0.58, y, frac, ha="left", va="center", fontsize=11, color=ck.INK, transform=tr)
        ax.text(0.70, y, f'{r["pct"]:.2f}%', ha="left", va="center", fontsize=11.5,
                color=ck.INK, fontweight="bold", transform=tr)
    return fig


# ---------- 组别×剂次 AE：横条=发生率，右侧例数/接种人数 ----------
def dash_ae_groups(plt, records, show_site):
    """records=[{site,group,dose,n,events,N,pct}]"""
    nrows = len(records)
    fig, ax, hy, row0 = ck.canvas(plt, nrows, row_h=ck.CHART_OPTS["row_h_wide"], hy=-1.12)
    if show_site:
        gx, dx, bl, br, fx = 16, 30, 38, 78, 92
        heads = [(0, "现场", "left"), (gx, "组别", "left")]
    else:
        gx, dx, bl, br, fx = 0, 13, 22, 80, 92
        heads = [(gx, "组别", "left")]
    heads += [(dx, "剂次", "left"), (bl, "发生率", "left"), (fx, "例数/接种人数", "right")]
    ck.header(ax, heads, hy, tr=None)
    yb = nrows + 0.10
    scale = ck.grid(ax, bl, br, 100, -0.36, yb, top_offset=0.22, percent=True)
    seen, prev_site = set(), None
    for i, r in enumerate(records):
        y = i
        key_group = (r.get("site"), r["group"]) if show_site else (r["group"],)
        if show_site and r.get("site") != prev_site:
            if prev_site is not None:
                ax.hlines(y - 0.5, 0, 95, color=ck.SEP, linewidth=1, linestyle=(0, (5, 5)), zorder=2)
            ax.text(0, y, r["site"], ha="left", va="center", fontsize=12.5, color=ck.INK, fontweight="bold")
            prev_site = r.get("site")
        if key_group not in seen:
            ax.text(gx, y + 0.02, group_label(r["group"]), ha="left", va="center", fontsize=11.5, color=ck.INK)
            seen.add(key_group)
        d = int(r["dose"])
        ax.text(dx, y + 0.02, f"第{d}剂", ha="left", va="center", fontsize=10.5,
                color=ck.DOSE_TXT.get(d, ck.MID), fontweight="bold")
        w = max(r["pct"], 0) * scale
        ax.barh(y, w, left=bl, height=0.42, color=ck.DOSE_BAR.get(d, ck.MID), edgecolor="none", zorder=3)
        ax.text(bl + w + 0.8, y, f'{r["pct"]:.2f}%', va="center", ha="left", fontsize=9.5, color=ck.INK)
        ax.text(fx, y, f'{r["n"]}/{r["N"]}', va="center", ha="right", fontsize=9, color=ck.MUTED)
    return fig


# ---------- 多现场并列：先按剂次分、再按组别分，纳入全部组别 ----------
def dash_ae_sites(plt, records, sites, site_colors):
    keys = sorted({(int(r["dose"]), r["group"]) for r in records},
                  key=lambda dg: (dg[0], _group_key(dg[1])))
    data = {(r["site"], int(r["dose"]), r["group"]): r for r in records}
    nrows = len(keys)
    has_single_site = any(sum(1 for s in sites if (s, d, g) in data) < len(sites) for d, g in keys)
    bottom_pad = 0.85 if has_single_site else 0.55
    fig, ax, hy, row0 = ck.canvas(plt, nrows, row_h=ck.CHART_OPTS["row_h_compare"], hy=-1.12, bottom_pad=bottom_pad)
    dx, gx, bl, br, fx = 0, 10, 22, 80, 92
    ck.header(ax, [(dx, "剂次", "left"), (gx, "组别", "left"),
                   (bl, "发生率", "left"), (fx, "例数/接种人数", "right")], hy)
    yb = nrows + 0.10
    scale = ck.grid(ax, bl, br, 100, -0.42, yb, top_offset=0.24, percent=True)
    seen_dose = set()
    for i, (d, g) in enumerate(keys):
        y = i
        if d not in seen_dose:
            ax.text(dx, y + 0.02, f"第{d}剂", ha="left", va="center", fontsize=11.5,
                    color=ck.DOSE_TXT.get(d, ck.MID), fontweight="bold")
            if i > 0:
                ax.hlines(y - 0.5, 0, 95, color=ck.SEP, linewidth=1.2, linestyle=(0, (5, 5)), zorder=2)
            seen_dose.add(d)
        ax.text(gx, y + 0.02, group_label(g), ha="left", va="center", fontsize=11.5, color=ck.INK)
        present = [s for s in sites if (s, d, g) in data]
        step = 0.26
        for j, s in enumerate(present):
            r = data[(s, d, g)]
            yy = y if len(present) == 1 else y + (j - (len(present) - 1) / 2) * step
            w = max(r["pct"], 0) * scale
            ax.barh(yy, w, left=bl, height=0.26, color=site_colors[s], edgecolor="none", zorder=3)
            ax.text(bl + w + 0.8, yy, f'{r["pct"]:.2f}%', va="center", ha="left",
                    fontsize=9.5, color=ck.INK)
            ax.text(fx, yy, f'{r["n"]}/{r["N"]}', va="center", ha="right",
                    fontsize=8.5, color=ck.INK if _is_dark_hex(site_colors[s]) else "#367AA6")
    if has_single_site:
        ax.text(0, nrows + 0.62, "注：仅单一现场有数据的组别仅绘制该现场柱形",
                ha="left", va="center", fontsize=9, color=ck.MUTED)
    ax.set_ylim(nrows + bottom_pad, -2.05)
    from matplotlib.patches import Patch
    ax.legend(handles=[Patch(color=site_colors[s], label=s) for s in sites],
              loc="upper left", bbox_to_anchor=(0.0, 1.0), ncol=len(sites), frameon=False,
              fontsize=10.5, handlelength=1.1, handleheight=0.9, columnspacing=1.2)
    return fig


# ---------- 单一竖柱 + 右轴发生率 ----------
def vertical_metric(plt, rows, ylabel="人数", rate=True):
    """rows=[(site,n,N,pct)]"""
    fig, ax = plt.subplots(figsize=(7.2, 4.2))
    fig.subplots_adjust(left=0.10, right=0.88, top=0.96, bottom=0.16)
    x = list(range(len(rows)))
    vals = [r[1] for r in rows]
    ax.bar(x, vals, width=0.20, color=[ck.SITE_DEFAULT.get(r[0], ck.DARK) for r in rows],
           zorder=3, edgecolor="none")
    top = max(vals + [1])
    ax.set_ylim(0, top * 1.35)
    ax.set_ylabel(ylabel, fontsize=11, color=ck.INK)
    ax.set_xticks(x)
    ax.set_xticklabels([f"{r[0]}\nn/N={r[1]}/{r[2]}" for r in rows], fontsize=11.5, color=ck.INK)
    ax.tick_params(axis="x", length=0)
    ax.grid(axis="y", color=ck.GRID, linestyle=(0, (4, 4)), linewidth=1)
    ax.set_axisbelow(True)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color(ck.AXIS)
    ax.spines["bottom"].set_color(ck.AXIS)
    ax.tick_params(axis="y", labelsize=9, colors=ck.MUTED)
    if rate:
        ax2 = ax.twinx()
        ax2.plot(x, [r[3] for r in rows], color=ck.SLATE_TOTAL, linewidth=1.6, marker="o", ms=7,
                 zorder=4, label="发生率")
        ax2.set_ylim(0, 100)
        ax2.set_ylabel("发生率 (%)", fontsize=11, color=ck.MUTED)
        ax2.tick_params(axis="y", labelsize=9, colors=ck.MUTED)
        ax2.spines["top"].set_visible(False)
        ax2.spines["right"].set_color(ck.AXIS)
        ax2.grid(False)
        ax2.legend(loc="upper right", fontsize=10, frameon=False, borderpad=0.6, handlelength=1.6)
    for xi, (s, n, N, p) in zip(x, rows):
        ax.text(xi, n + top * 0.16, f"{n}人", ha="center", va="bottom", fontsize=11, color=ck.INK, fontweight="bold")
        if p is not None:
            ax.text(xi, n + top * 0.05, f"发生率{p:.2f}%", ha="center", va="bottom",
                    fontsize=10.5, color=ck.MUTED)
    return fig


def severity_bars(plt, labels, values, colors):
    """Single-site severity bars; x = severity, y = 条数."""
    fig, ax = plt.subplots(figsize=(6.4, 3.6))
    fig.subplots_adjust(left=0.14, right=0.97, top=0.96, bottom=0.14)
    bars = ax.bar(labels, values, color=colors, width=0.50, edgecolor="none", zorder=3)
    ax.bar_label(bars, padding=6, fontsize=11, color=ck.INK, fontweight="bold")
    ax.set_ylim(0, max(values + [1]) * 1.22)
    ax.grid(axis="y", color=ck.GRID, linestyle=(0, (4, 4)), linewidth=1)
    ax.set_axisbelow(True)
    ax.tick_params(axis="x", length=0, colors=ck.INK, labelsize=11)
    ax.tick_params(axis="y", length=0, colors=ck.MUTED, labelsize=9)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color(ck.AXIS)
    ax.spines["bottom"].set_color(ck.AXIS)
    ax.set_ylabel("问题数量（条）", fontsize=10, color=ck.INK)
    return fig


def pie_chart(plt, positive, colors, unit, total, center_label=None):
    fig, ax = plt.subplots(figsize=(8.6, max(4.4, len(positive) * .38)))
    vals = [v for _, v in positive]
    slice_colors = [colors[k] for k, _ in positive]
    wedges, _, autotexts = ax.pie(
        vals, colors=slice_colors, startangle=90, counterclock=False,
        autopct=lambda p: f"{p:.1f}%" if p >= 5 else "",
        pctdistance=0.79,
        wedgeprops={"width": 0.42, "edgecolor": "white", "linewidth": 2.0},
    )
    for txt, col in zip(autotexts, slice_colors):
        txt.set_color("#FFFFFF" if _is_dark_hex(col) else ck.INK)
        txt.set_fontsize(10.5)
        txt.set_fontweight("bold")
    ax.text(0, 0.08, str(total), ha="center", va="center", fontsize=22,
            color=ck.INK, fontweight="bold")
    ax.text(0, -0.18, center_label or f"总计（{unit}）", ha="center", va="center",
            fontsize=10.5, color=ck.MUTED)
    ax.legend(wedges, [textwrap.fill(f"{k}  {v}{unit}（{v / total * 100:.1f}%）", 22)
                       for k, v in positive],
              loc="center left", bbox_to_anchor=(1, .5), frameon=False, fontsize=10.5,
              labelcolor=ck.INK)
    return fig


# ---------- 数据分析型解读底稿（含整体态势、对比差值、集中度与极值，供模型进一步润色） ----------
def _join_site_rows(rows, unit="人"):
    return "、".join(f'{r["site"]}{r["n"]}{unit}（{r["pct"]:.2f}%）' for r in rows)


def _total_pct(rows):
    n = sum(r["n"] for r in rows)
    N = sum(r["N"] for r in rows)
    return n, N, ck.pct(n, N)


def _interp_people(rows, label):
    n, N, p = _total_pct(rows)
    total = f"总体{label}发生率为{p:.2f}%（{n}/{N}人）" if p is not None else f"合计{n}人"
    if len(rows) >= 2 and all(r.get("pct") is not None for r in rows):
        hi = max(rows, key=lambda r: r["pct"])
        lo = min(rows, key=lambda r: r["pct"])
        diff = hi["pct"] - lo["pct"]
        if diff < 0.01:
            cmp_txt = f"各现场水平相当（均为{hi['pct']:.2f}%）"
        elif lo["pct"] == 0:
            cmp_txt = f"{hi['site']}为{hi['pct']:.2f}%（{hi['n']}人），{lo['site']}未发生（0人），事件集中在{hi['site']}"
        else:
            cmp_txt = (f"{hi['site']}（{hi['pct']:.2f}%，{hi['n']}人）高于{lo['site']}"
                       f"（{lo['pct']:.2f}%，{lo['n']}人）{diff:.2f}个百分点")
        return f"{total}；现场间比较，{cmp_txt}。"
    return f"{total}（{_join_site_rows(rows)}）。"


def _interp_vaccination(rows, site):
    low = [r for r in rows if r["pct"] < 100]
    if not low:
        return f"{site}共{len(rows)}个已核实组别剂次的接种完成率均达100.00%，整体接种推进均衡、无未接种缺口。"
    done_cnt = len(rows) - len(low)
    parts = [f'{group_label(r["group"])}第{int(r["dose"])}剂{r["pct"]:.2f}%（尚余{r["remaining"]}人）' for r in low]
    return (f"{site}共{len(rows)}个已核实组别剂次，其中{done_cnt}个已达100.00%；"
            f"未达标集中在" + "、".join(parts) + "，需结合访视窗口持续关注。")


def _interp_ae_groups(rows, prefix=""):
    top = max(rows, key=lambda r: r["pct"])
    low = min(rows, key=lambda r: r["pct"])
    n, N, p = _total_pct(rows)
    return (f"{prefix}共覆盖{len(rows)}个组别剂次，整体AE发生率为{p:.2f}%（{n}/{N}人次），"
            f"各组别剂次波动在{low['pct']:.2f}%～{top['pct']:.2f}%之间；"
            f"其中{group_label(top['group'])}第{int(top['dose'])}剂最高（{top['pct']:.2f}%，{top['n']}/{top['N']}），"
            f"{group_label(low['group'])}第{int(low['dose'])}剂最低（{low['pct']:.2f}%，{low['n']}/{low['N']}）。")


def _interp_ae_sites(records):
    doses = sorted({int(r["dose"]) for r in records})
    groups = sorted({r["group"] for r in records}, key=_group_key)
    top = max(records, key=lambda r: r["pct"])
    low = min(records, key=lambda r: r["pct"])
    by_dg = {}
    for r in records:
        by_dg.setdefault((int(r["dose"]), r["group"]), []).append(r)
    paired = [(dg, vals) for dg, vals in by_dg.items() if len(vals) >= 2]
    diff_part = ""
    if paired:
        max_dg, max_vals = max(paired, key=lambda kv: max(v["pct"] for v in kv[1]) - min(v["pct"] for v in kv[1]))
        hi = max(max_vals, key=lambda v: v["pct"])
        lo = min(max_vals, key=lambda v: v["pct"])
        gap = hi["pct"] - lo["pct"]
        diff_part = (f"；双现场共有{len(paired)}个剂次组别对比中，第{max_dg[0]}剂{group_label(max_dg[1])}差异最大"
                     f"（{hi['site']}{hi['pct']:.2f}%对比{lo['site']}{lo['pct']:.2f}%，相差{gap:.2f}个百分点）")
    return (f"全图覆盖{len(doses)}个剂次、{len(groups)}个组别，AE发生率分布区间为{low['pct']:.2f}%～{top['pct']:.2f}%，"
            f"峰值出现在第{int(top['dose'])}剂{top['site']}{group_label(top['group'])}（{top['pct']:.2f}%，{top['n']}/{top['N']}）"
            f"{diff_part}。")


def _interp_issues(data, site):
    severity = data["severity"]
    total = data["total"]
    order = [k for k in ("严重", "中度", "轻微") if k in severity]
    parts = "、".join(f"{k}{severity[k]}条" for k in order)
    if not total:
        return f"{site}本次未发现质控问题。"
    mild = severity.get("轻微", 0)
    sev_hi = severity.get("严重", 0) + severity.get("中度", 0)
    mild_pct = mild / total * 100
    focus = "无严重问题" if severity.get("严重", 0) == 0 else f"含严重问题{severity['严重']}条需优先整改"
    return (f"{site}共纳入{total}条质控问题（{parts}），以轻微问题为主（占{mild_pct:.1f}%），"
            f"{focus}，中度及以上合计{sev_hi}条（{sev_hi / total * 100:.1f}%）。")


def _interp_categories(cats, site):
    positive = [(k, v) for k, v in sorted(cats.items(), key=lambda x: (-x[1], x[0])) if v > 0]
    total = sum(v for _, v in positive)
    if not positive:
        return f"{site}问题类别为空。"
    k1, v1 = positive[0]
    if len(positive) >= 2:
        k2, v2 = positive[1]
        top2 = (v1 + v2) / total * 100
        return (f"{site}问题分布高度集中在“{k1}”（{v1}条，{v1 / total * 100:.1f}%）"
                f"与“{k2}”（{v2}条，{v2 / total * 100:.1f}%），前两类合计占比达{top2:.1f}%，是后续核查与培训的重点方向。")
    return f"{site}共{total}条问题全部集中在“{k1}”（100.0%）。"


def _interp_composition(counts, unit, label):
    positive = [(k, v) for k, v in sorted(counts.items(), key=lambda x: (-x[1], x[0])) if v > 0]
    total = sum(v for _, v in positive)
    if not positive:
        return f"{label}为0{unit}。"
    k1, v1 = positive[0]
    if len(positive) >= 2:
        k2, v2 = positive[1]
        top2 = (v1 + v2) / total * 100
        return (f"{label}共{total}{unit}，呈现明显头部集中特征：首位为“{k1}”（{v1}{unit}，{v1 / total * 100:.1f}%），"
                f"其次为“{k2}”（{v2}{unit}，{v2 / total * 100:.1f}%），前两项合计占{top2:.1f}%。")
    return f"{label}共{total}{unit}，全部为“{k1}”（100.0%）。"


def _interp_enrollment(sites, rr=None):
    items = [(s, d) for s, d in sorted(sites.items()) if d.get("enrolled") is not None]
    tot_n = sum(d["enrolled"] for _, d in items)
    tot_N = sum(d["planned"] for _, d in items if d.get("planned") is not None)
    all_done = all((d.get("enrollment_pct") or 0) >= 100 for _, d in items if d.get("planned"))
    summary_txt = "、".join(
        f'{s}{d["enrolled"]}/{d["planned"]}人（{d["enrollment_pct"]:.2f}%）'
        if d.get("planned") is not None and d.get("enrollment_pct") is not None
        else f'{s}{d["enrolled"]}人'
        for s, d in items
    )
    if tot_N:
        tot_pct = tot_n / tot_N * 100
        status = "两现场全部具体组别均已按计划满额入组" if (all_done and len(items) == 2) else (
            "各组别均已按计划满额入组" if all_done else "部分组别尚有入组余量"
        )
        return f"总体入组完成率达{tot_pct:.2f}%（{tot_n}/{tot_N}人），{status}；分现场看，{summary_txt}。"
    return f"累计入组{tot_n}人（{summary_txt}）。"


def render(summary, output_dir, font=None):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager

    out = Path(output_dir)
    chart_dir = out / "charts"
    chart_dir.mkdir(exist_ok=True)
    manifest = []
    try:
        if font:
            font_manager.fontManager.addfont(font)
            family = font_manager.FontProperties(fname=font).get_name()
        else:
            family = None
            installed = {f.name for f in font_manager.fontManager.ttflist}
            for candidate in ("Noto Sans CJK SC", "Microsoft YaHei", "SimHei", "Source Han Sans SC",
                              "WenQuanYi Micro Hei", "Arial Unicode MS"):
                if candidate in installed:
                    family = candidate
                    break
            if not family:
                raise ValueError("未找到中文字体，请通过--font提供本地中文字体")
        plt.rcParams.update({"font.family": family, "font.size": 11, "axes.unicode_minus": False,
                             "figure.facecolor": "white", "axes.spines.top": False,
                             "axes.spines.right": False, "savefig.dpi": ck.CHART_OPTS["dpi"]})
    except Exception as exc:
        (out / "chart_manifest.json").write_text(
            json.dumps([{"status": "failed", "reason": str(exc)}], ensure_ascii=False, indent=2), encoding="utf-8")
        return

    def save(fig, kind, site, data, name, interp, layout="full", pair=None, order=(99, 0), part=""):
        token = hashlib.sha256((kind + site + part).encode()).hexdigest()[:12]
        file = f"charts/{kind}_{token}.png"
        size = ck.save(fig, out / file, plt)
        width, height = size if size else (None, None)
        manifest.append({"status": "created", "kind": kind, "site": site, "part": part,
                         "file": file, "data": data, "name": name, "interpretation": interp,
                         "layout": layout, "pair": pair, "order": list(order),
                         "width": width, "height": height,
                         "display_scale": ck.display_scale(width)})

    def skip(kind, site, reason):
        manifest.append({"status": "omitted", "kind": kind, "site": site, "reason": reason})

    sites = summary["sites"]
    site_colors = site_palette(sites, summary.get('chart_settings', {}).get('site_colors'))
    site_index = {s: i for i, s in enumerate(sorted(sites))}
    word = _sites_word(len(sites))

    # 图1 入组
    enrollment = summary.get('site_enrollment') or []
    for row in enrollment:
        if row['n'] is None or row['N'] is None:
            skip('enrollment', row['site'], row['group'] + '缺少已核验入组人数或计划；该组不显示完成率')
    rr = [r for r in enrollment if r['n'] is not None and r['N'] is not None]
    if rr:
        rr.sort(key=lambda r: (r['group'], r['site']))
        x, offset = [], 0
        for i, r in enumerate(rr):
            if i and r['group'] != rr[i - 1]['group']:
                offset += .7
            x.append(i + offset)
        fig, ax = plt.subplots(figsize=(max(10, len(rr) * .9), 5.2))
        fig.subplots_adjust(left=.10, right=.90, top=.95, bottom=.16)
        vals = [r['n'] for r in rr]
        ax.bar(x, vals, width=0.86, color=[site_colors[r['site']] for r in rr], zorder=3)
        ax.bar(x, [max(r['N'] - r['n'], 0) for r in rr], bottom=vals, width=0.86,
               color=ck.ICE_BLUE, label='未入组', zorder=2)
        for xi, r in zip(x, rr):
            ax.text(xi, r['n'] + max(vals + [1]) * .03, f"{r['n']}/{r['N']}",
                    ha='center', va='bottom', fontsize=10, color=ck.INK, fontweight='bold')
        ax.set_ylim(0, max([r['N'] for r in rr] + [1]) * 1.25)
        ax.set_xticks(x, [r['group'] + '\n' + r['site'] for r in rr], fontsize=9, color=ck.INK)
        ax.grid(axis='y', color=ck.GRID, linestyle=(0, (4, 4)), linewidth=1)
        ax.set_axisbelow(True)
        ax.spines['left'].set_color(ck.AXIS)
        ax.spines['bottom'].set_color(ck.AXIS)
        ax.tick_params(length=0, colors=ck.INK)
        right = ax.twinx()
        right.set_ylabel('入组完成率（%）', fontsize=10, color=ck.MUTED)
        right.set_ylim(0, max([r['pct'] or 0 for r in rr] + [100]) * 1.15)
        right.spines['top'].set_visible(False)
        right.spines['right'].set_color(ck.AXIS)
        right.tick_params(colors=ck.MUTED)
        right.plot(x, [r['pct'] if r['pct'] is not None else math.nan for r in rr],
                   color=GRAY, marker='o', label='完成率')
        right.legend(loc='upper right', frameon=False)
        from matplotlib.patches import Patch
        ax.legend(handles=[Patch(facecolor=site_colors[s], label=s + '已入组') for s in sorted({r['site'] for r in rr})]
                  + [Patch(facecolor=ck.ICE_BLUE, label='未入组')], loc='upper left', ncol=3, frameon=False)
        save(fig, 'enrollment', '全部现场', rr,
             f"{word}具体组别入组与计划比较", _interp_enrollment(sites),
             layout="full", order=(0, 0), part="进度详情")
    else:
        skip('enrollment', '全部现场', '缺少现场分组计划')

    vac = summary.get("vaccination_progress") or []
    omitted = summary.get("vaccination_progress_omissions") or []
    for site in sorted(sites):
        rows = [r for r in vac if r["site"] == site]
        missing = [r for r in omitted if r["site"] == site]
        if not rows:
            reason = "无可绘制的已核验组别剂次"
            if missing:
                reason += "，详见 report_facts.json 的 vaccination_progress_omissions"
            skip("vaccinations", site, reason)
            continue
        fig = vaccination_progress_chart(plt, site, rows, bool(missing), site_colors)
        save(fig, "vaccinations", site, {"rows": rows, "omissions": missing},
             f"{site}各组别各剂接种进度", _interp_vaccination(rows, site),
             layout="full", order=(1, site_index[site]), part="进度详情")

    # 30分钟AE构成
    for key, title in [('ae30', '接种后30分钟内AE类型构成')]:
        values = summary.get('combined_types', {}).get(key)
        if values is None:
            skip(key, '全部现场', '数据不完整')
            continue
        positive = [(k, v) for k, v in sorted(values.items(), key=lambda x: (-x[1], x[0])) if v > 0]
        if not positive:
            skip(key, '全部现场', '确认0条/次，不绘空饼；相应表格填0')
            continue
        total = sum(v for _, v in positive)
        colors = mono_pie_colors(positive)
        fig = pie_chart(plt, positive, colors, '次', total, center_label='例次')
        save(fig, key, '全部现场', {"counts": values, "unit": "次"},
             f"{title}（以{total}例次计）", _interp_composition(values, "次", "30分钟内AE"),
             layout="inline", order=(3, 0), part="进度详情")

    # 现场级人数/例次指标：3级AE、SAE、偏离、违背
    for key, evkey, bar_header, right_header, label, order in [
            ('grade3', 'grade3', '发生例次', '例数/接种人数', '3级AE', (4, 0)),
            ('sae', 'sae_events', '发生例次', '例数/接种人数', 'SAE', (5, 0)),
            ('deviation', 'deviations', '发生例次', '例数/接种人数', '方案偏离', (6, 0)),
            ('violation', 'violations', '发生例次', '例数/接种人数', '方案违背', (8, 0))]:
        picked = [(site, d) for site, d in sorted(sites.items()) if d.get(key + '_rate', {}).get('n') is not None]
        if not picked:
            continue
        rows = [{'site': s, 'events': 0 if d.get(evkey) is None else d.get(evkey),
                 'n': d[key + '_rate']['n'], 'N': d[key + '_rate']['N'],
                 'pct': d[key + '_rate']['pct']} for s, d in picked]
        if key in ('deviation', 'violation'):
            # 竖柱（细柱）+ 右轴发生率折线
            fig = vertical_metric(plt, [(r['site'], r['n'], r['N'], r['pct']) for r in rows])
        else:
            fig = dash_site_metric(plt, rows, bar_header, right_header, True)
        save(fig, key + '_people', '全部现场', rows,
             f"{word}{label}发生情况", _interp_people(rows, label),
             layout="full", pair=f"{key}_pair" if key in ('deviation', 'violation') else None,
             order=order, part="不良事件发生率" if key != 'deviation' else "进度详情")

    # 脱落
    rr = [(s, d) for s, d in sorted(sites.items()) if d.get('dropout_pct') is not None]
    if rr:
        rows = [{'site': s, 'events': d['dropouts'], 'n': d['dropouts'],
                 'N': d['enrolled'], 'pct': d['dropout_pct']} for s, d in rr]
        fig = dash_site_metric(plt, rows, '脱落人数', '脱落/入组', False, pct_header='脱落率')
        save(fig, 'dropouts', '全部现场', rows,
             f"{word}脱落率", _interp_people(rows, "脱落"), layout="full", order=(2, 0), part="进度详情")

    # 偏离/违背类型构成（单现场饼图）
    for key, label, order in [('deviation', '方案偏离', 7), ('violation', '方案违背', 9)]:
        for site, data in sorted(sites.items()):
            counts = data.get(key + '_types')
            if counts is None:
                continue
            positive = [(k, v) for k, v in sorted(counts.items(), key=lambda x: (-x[1], x[0])) if v > 0]
            if not positive:
                skip(key, site, '确认0条/次，不绘空饼；相应表格填0')
                continue
            if len(positive) > 8:
                tail = positive[7:]
                positive = positive[:7] + [("其余类别（合计）", sum(v for _, v in tail))]
            total = sum(v for _, v in positive)
            colors = mono_pie_colors(positive)
            fig = pie_chart(plt, positive, colors, '次', total, center_label=f"{site}{label[2:]}例次")
            save(fig, key, site, {"counts": counts, "unit": "次"},
                 f"{site}{label}类型构成（以{total}例次计）",
                 _interp_composition(counts, "次", f"{site}{label}类型"),
                 layout="inline", order=(order, site_index[site]),
                 pair=f"{key}_pair", part="进度详情")

    # 单现场AE：具体组别×剂次
    grade_rows = [r for r in (summary.get('ae_grade_table') or [])
                  if r.get('grade') == '全部AE' and r.get('N') and r.get('pct') is not None]
    ae_sites_setting = summary.get('chart_settings', {}).get(
        'ae_group_sites', summary.get('chart_settings', {}).get('ae_age_sites', sorted(sites)))
    # 单现场组别×剂次图默认不单独出图（与合并对比图重复），仅在设置 keep_site_ae 时保留
    keep_site_ae = bool((summary.get('chart_settings') or {}).get('keep_site_ae'))
    per_site_ae = []
    for site in ae_sites_setting:
        rr = [r for r in grade_rows if r['site'] == site]
        rr.sort(key=lambda r: (_group_key(r['group']), int(r['dose'])))
        if not rr:
            skip('ae_groups', site, '无已核验的具体组别剂次AE数据')
            continue
        per_site_ae.append((site, rr))
        if not keep_site_ae:
            continue
        fig = dash_ae_groups(plt, rr, True)
        save(fig, 'ae_groups', site, rr, f"{site}各组别各剂次AE发生率",
             _interp_ae_groups(rr, f"{site}"), layout="full",
             order=(12, site_index.get(site, 0)), part="不良事件发生率")
    if not keep_site_ae and per_site_ae:
        skip('ae_groups', '全部现场', '默认使用合并对比图，单现场图未生成；需保留时设置 charts.keep_site_ae')

    # 全部现场合计（共享组跨现场合并）
    combined = {}
    for r in grade_rows:
        k = (r['group'], int(r['dose']))
        c = combined.setdefault(k, {'group': r['group'], 'dose': r['dose'], 'n': 0, 'events': 0, 'N': 0})
        c['n'] += r['n']; c['events'] += r['events']; c['N'] += r['N']
    comb_rows = []
    for k, c in combined.items():
        c = dict(c)
        c['pct'] = ck.pct(c['n'], c['N'])
        comb_rows.append(c)
    if comb_rows:
        comb_rows.sort(key=lambda r: (_group_key(r['group']), int(r['dose'])))
        fig = dash_ae_groups(plt, comb_rows, False)
        save(fig, 'ae_overall', '全部现场', comb_rows, "全部现场各组别各剂次AE发生率",
             _interp_ae_groups(comb_rows), layout="full", order=(11, 0), part="不良事件发生率")

    # 两现场及以上各剂次各组别AE发生率对比（图13：先按剂次分、再按组别分，纳入全部组别）
    if len(per_site_ae) >= 2:
        records = []
        for site, rr in per_site_ae:
            for r in rr:
                records.append({**r, 'site': site})
        if records:
            fig = dash_ae_sites(plt, records, [s for s, _ in per_site_ae], site_colors)
            save(fig, 'ae_sites_compare', '全部现场', records,
                 f"{_sites_word(len(per_site_ae))}各剂次各组别AE发生率比较",
                 _interp_ae_sites(records), layout="full", order=(10, 0), part="不良事件发生率")

    # 历史哑铃图：两现场共有组别×剂次，默认保留（可通过 charts.keep_dumbbell=false 关闭）
    if (summary.get('chart_settings') or {}).get('keep_dumbbell', True):
        from matplotlib.lines import Line2D
        common = set.intersection(*[{r['group'] for r in grade_rows if r['site'] == s} for s in sorted(sites)]) if sites else set()
        items = []
        for g in sorted(common, key=_group_key):
            for dose in sorted({r['dose'] for r in grade_rows if r['group'] == g}, key=int):
                vals = []
                for s in sorted(sites):
                    hit = [r for r in grade_rows if r['site'] == s and r['group'] == g and r['dose'] == dose]
                    if hit:
                        vals.append((s, hit[0]))
                if len(vals) >= 2:
                    items.append((g, dose, vals))
        if items:
            fig, ax = plt.subplots(figsize=(9.5, max(4.8, len(items) * .55 + 1.5)), layout='constrained')
            ys = list(range(len(items)))[::-1]
            for y, (g, dose, vals) in zip(ys, items):
                pcts = [r['pct'] for s, r in vals]
                ax.plot([min(pcts), max(pcts)], [y, y], color=ck.AXIS, lw=2, zorder=1)
                close = max(pcts) - min(pcts) < 10
                for s, r in sorted(vals, key=lambda item: item[1]['pct']):
                    ax.scatter(r['pct'], y, s=65, color=site_colors[s], zorder=3)
                    dy = -17 if close and r['pct'] == min(pcts) else 8
                    txt_col = site_colors[s] if _is_dark_hex(site_colors[s]) else "#367AA6"
                    ax.annotate(f"{r['pct']:.2f}%", (r['pct'], y), xytext=(0, dy),
                                textcoords='offset points', ha='center', fontsize=8.5, color=txt_col)
            ax.set_yticks(ys, [f'{g} 第{dose}剂' for g, dose, vals in items])
            ax.set_xlim(0, max(105, max(r['pct'] for g, dose, vals in items for s, r in vals) + 10))
            ax.set_xlabel('人数发生率（%）', color=ck.MUTED)
            ax.grid(axis='x', color=ck.GRID, linestyle=(0, (4, 4)))
            ax.set_axisbelow(True)
            ax.legend(handles=[Line2D([0], [0], marker='o', color='none', markerfacecolor=site_colors[s],
                                      markersize=8, label=s) for s in sorted(sites)],
                      loc='lower right', frameon=False)
            gaps = [(g, dose, max(r['pct'] for s, r in vals) - min(r['pct'] for s, r in vals)) for g, dose, vals in items]
            biggest = max(gaps, key=lambda x: x[2])
            save(fig, 'ae_sites', '全部现场', items,
                 f"{_sites_word(len(sites))}共有组别各剂次AE发生率比较",
                 f"两现场共有{len(items)}个组别剂次，{group_label(biggest[0])}第{biggest[1]}剂差距最大（{biggest[2]:.2f}个百分点）。",
                 layout="full", order=(12, 90), part="不良事件发生率")

    # 问题：程度柱图与类别饼图并排，按现场拆分
    for site, data in sorted(sites.items()):
        issues = data.get('issues')
        if issues is None:
            skip('issue_severity', site, '缺少该现场最终问题清单')
            continue
        sev, cats = issues['severity'], issues['categories']
        order_labels = [k for k in ('严重', '中度', '轻微', '建议') if k in sev]
        order_labels += sorted(k for k in sev if k not in order_labels)
        fig = severity_bars(plt, order_labels, [sev[k] for k in order_labels],
                            [SEVERITY_COLORS.get(k, PALETTE[i % len(PALETTE)]) for i, k in enumerate(order_labels)])
        save(fig, 'issue_severity', site, {"severity": sev, "total": issues["total"],
                                           "labels": order_labels},
             f"{site}{_site_word(site)}问题程度分布", _interp_issues(issues, site), layout="inline",
             order=(20 + site_index[site], 0), pair=f"issue_{site}", part="质控问题")
        positive = [(k, v) for k, v in sorted(cats.items(), key=lambda x: (-x[1], x[0])) if v > 0]
        if not positive:
            skip('issue_categories', site, '确认0条，不绘空饼')
            continue
        total = sum(v for _, v in positive)
        colors = mono_pie_colors(positive)
        fig = pie_chart(plt, positive, colors, '条', total, center_label=f"{site}问题条数")
        save(fig, 'issue_categories', site, {"counts": cats, "unit": "条"},
             f"{site}{_site_word(site)}问题类别构成", _interp_categories(cats, site), layout="inline",
             order=(20 + site_index[site], 1), pair=f"issue_{site}", part="质控问题")

    created = sorted([m for m in manifest if m["status"] == "created"],
                     key=lambda m: (m["order"], m["kind"]))
    for i, m in enumerate(created, 1):
        m["figure_no"] = i
    manifest = created + [m for m in manifest if m["status"] != "created"]
    (out / 'chart_manifest.json').write_text(json.dumps(manifest, ensure_ascii=False,
                                                        indent=2, allow_nan=False), encoding='utf-8')
