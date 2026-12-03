"""Read-only acceptance checks for a QC report (figures, placeholders, tables).

Input MUST be a `lark-cli docs +fetch --detail full` response (JSON) or the raw document XML
(--detail simple strips inline background-color spans and will fail highlight verification).
Checks:
1. 图号从 1 连续、无重复
2. 每个“图N 名称”段落位于其图片之前，且与上一张图不重复
3. 每张图后存在解读段（非图名、非空、长度 >= 10）
4. 每个 <img> 都带 src/token/path/url（否则服务端会降级为空段落）
5. 图片显示宽度（width×scale）为 810 或 520（左右并排）±6
6. 人工占位【待人工填写：X】与黄色底纹 span 数量一致（强校验，计入 problems）
7. 全文表格不得存在空白单元格（无法填写/无内容须用“/”占位，多余空行须删除）
8. 进度汇总表末行“数据链接”的入组链接须合并入组人数与入组比例两列（colspan="2"）
9. “最新版项目资料”表须同时包含方案、知情同意书、研究者手册三类且无空白单元格
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

NAME_RE = re.compile(r"图(\d+)\s([^<\n]{2,40}?)(?:</b>|</span>|</p>)")
IMG_RE = re.compile(r"<img\s[^>]*>")
WIDTH_RE = re.compile(r'width="(\d+)"')
SCALE_RE = re.compile(r'scale="([0-9.]+)"')
PLACEHOLDER_RE = re.compile("【待人工填写：")
YELLOW_RE = re.compile(r'background-color="(?:yellow|light-yellow|rgb\(255,233,40\))"')
TD_RE = re.compile(r"<td\b[^>]*>(.*?)</td>", re.S)
EMPTY_INFO_RE = re.compile(r"<li><b>(报告周期|监查员|上次数据周期)</b>：\s*</li>")
LINK_RE = re.compile(r"<a\b[^>]*>(.*?)</a>", re.S)
GENERIC_LINK_TEXTS = {"打开", "查看", "点击查看", "点击打开", "链接", "文件链接", "下载", "附件"}


def load_content(path):
    raw = Path(path).read_text(encoding="utf-8-sig")
    if raw.lstrip().startswith("{"):
        payload = json.loads(raw)
        doc = (payload.get("data") or {}).get("document") or {}
        return doc.get("content") or "", doc.get("revision_id")
    return raw, None


def text_of(fragment):
    return re.sub(r"<[^>]+>", "", fragment).replace("&amp;", "&").strip()


def check(content, expected=None):
    problems, warnings = [], []
    names = [(int(m.group(1)), text_of(m.group(2))) for m in NAME_RE.finditer(content)]
    numbers = [n for n, _ in names]
    if numbers:
        expected_seq = list(range(1, len(numbers) + 1))
        if numbers != expected_seq:
            problems.append(f"图号不连续或重复：{numbers}")

    images = list(IMG_RE.finditer(content))
    if not images:
        problems.append("文档中未找到任何 <img>")
    for m in images:
        attrs = m.group(0)
        if not any(re.search(rf'{k}="[^"]+"', attrs) for k in ("src", "token", "path", "url")):
            problems.append(f"图片缺少 src/token/path/url：{attrs[:120]}")
        wm, sm = WIDTH_RE.search(attrs), SCALE_RE.search(attrs)
        if wm and sm:
            shown = int(wm.group(1)) * float(sm.group(1))
            if not any(abs(shown - target) <= 6 for target in (810, 520)):
                warnings.append(f"图片显示宽度 {shown:.0f}px（width×scale），不是 810/520±6")

    # 每个图名后必须跟一张图，且图后要有解读段
    for idx, (num, name) in enumerate(names):
        start = NAME_RE.search(content, content.find(f"图{num} "))
        if not start:
            continue
        nxt = IMG_RE.search(content, start.end())
        if not nxt:
            problems.append(f"图{num} 图名后没有图片")
            continue
        end_of_img = content.find(">", nxt.end())
        # 并排双栏图位于 <grid> 内，共用 </grid> 后的联合解读段
        grid_close = content.find("</grid>", end_of_img)
        grid_open = content.find("<grid", end_of_img)
        search_from = grid_close + len("</grid>") if (grid_close != -1 and (grid_open == -1 or grid_close < grid_open) and grid_close - end_of_img < 1200) else end_of_img + 1
        after = content[search_from: search_from + 700]
        m = re.search(r"<p[^>]*>(.*?)</p>|<li[^>]*>(.*?)</li>", after, re.S)
        interp = text_of(m.group(0)) if m else ""
        if not interp:
            problems.append(f"图{num} 图片后没有解读段")
        elif interp.startswith(f"图{num}") or len(interp) < 18:
            problems.append(f"图{num} 解读段过短或无效（须包含数据分析描述）：{interp[:40]}")
        # 下一张图的图名必须在本图之后，避免顺序倒置
        if idx + 1 < len(names):
            nxt_name = content.find(f"图{names[idx + 1][0]} ", end_of_img)
            if nxt_name != -1 and nxt_name < end_of_img:
                problems.append(f"图{names[idx + 1][0]} 出现在图{num} 之前")

    placeholders = len(PLACEHOLDER_RE.findall(content))
    yellow = len(YELLOW_RE.findall(content))
    if placeholders != yellow:
        hint = "（请确认回读时使用了 --detail full，或补齐 <span background-color=\"yellow\">）" if (placeholders > 0 and yellow == 0) else ""
        problems.append(f"人工占位 {placeholders} 处，黄色高亮 {yellow} 处，必须保持一致{hint}")

    empty_info = EMPTY_INFO_RE.findall(content)
    if empty_info:
        problems.append(f"基本信息存在空白人工字段（应填黄色占位）：{empty_info}")

    # 全文表格不得存在空白单元格（无内容/不适用须填“/”，多余空行须删除）
    empty_cells = sum(1 for body in TD_RE.findall(content) if not text_of(body) and "<img" not in body)
    if empty_cells:
        problems.append(f"文档表格中存在 {empty_cells} 个空白单元格（无内容须填“/”，多余空行须删除）")

    # 检查进度汇总表末行“数据链接”的入组单元格是否 colspan="2" 合并
    link_row = re.search(r"<tr>\s*<td[^>]*>\s*<p[^>]*>\s*(?:<b>)?数据链接(?:</b>)?\s*</p>\s*</td>(.*?)</tr>", content, re.S)
    if link_row:
        row_html = link_row.group(1)
        if not re.search(r'<td[^>]*colspan="2"[^>]*>.*?入组.*?</td>', row_html, re.S):
            problems.append("进度汇总表末行“数据链接”的入组单元格未合并入组人数与入组比例两列（缺少 colspan=\"2\"）")

    # 检查“最新版项目资料”表：必含三类 + 文件链接列不得使用“打开”等泛化文字
    mat_tbl = re.search(r"最新版项目资料.*?(<table\b.*?</table>)", content, re.S)
    if mat_tbl:
        tbl_html = mat_tbl.group(1)
        tbl_txt = text_of(tbl_html)
        missing_cats = [c for c in ("方案", "知情同意书", "研究者手册") if c not in tbl_txt]
        if missing_cats:
            problems.append(f"最新版项目资料表缺少必含类别：{missing_cats}")
        bad_links = [text_of(lt) for lt in LINK_RE.findall(tbl_html) if text_of(lt) in GENERIC_LINK_TEXTS]
        if bad_links:
            problems.append(f"最新版项目资料表文件链接使用了泛化文字（应填简洁规范中文名）：{bad_links}")

    # 检查“进度概要”下方是否存在带黄色底纹的人工填写项目进度占位
    summary_sec = re.search(r"进度概要.*?(?=进度详情)", content, re.S)
    if summary_sec:
        sec_html = summary_sec.group(0)
        if not PLACEHOLDER_RE.search(sec_html):
            problems.append("进度概要下方缺少人工填写项目进度的黄色占位符（【待人工填写：当前项目进度与后续节点】）")

    if expected is not None and len(images) != expected:
        problems.append(f"图片数量 {len(images)}，期望 {expected}")

    return {
        "figures": len(names),
        "images": len(images),
        "max_figure": max(numbers) if numbers else 0,
        "placeholders": placeholders,
        "highlighted": yellow,
        "empty_table_cells": empty_cells,
        "problems": problems,
        "warnings": warnings,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--doc-json", help="docs +fetch 的 JSON 结果文件")
    parser.add_argument("--xml", help="文档 XML 文件")
    parser.add_argument("--manifest", help="chart_manifest.json，用于核对图片数量")
    parser.add_argument("--strict-warnings", action="store_true", help="警告也视为失败")
    args = parser.parse_args()
    if not args.doc_json and not args.xml:
        parser.exit(2, "需要 --doc-json 或 --xml\n")
    content, revision = load_content(args.doc_json or args.xml)
    expected = None
    if args.manifest:
        manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
        expected = sum(1 for m in manifest if m.get("status") == "created")
    result = check(content, expected)
    result["revision_id"] = revision
    print(json.dumps(result, ensure_ascii=False, indent=2))
    bad = result["problems"] or (args.strict_warnings and result["warnings"])
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
