"""Assemble the chart section and (optionally) write it into a Feishu doc.

Default is a dry run: it writes figures.xml / figure_plan.json into the result
directory so the report author can review the exact XML. With --execute it calls
lark-cli once to insert the whole section after an anchor block, then re-reads the
document revision and warns if anything was degraded.

Guard rails:
- every <img> must carry path / src / href, otherwise the write is refused
  (server degrades an image block without a source to an empty paragraph)
- one insert per run, never a range rebuild, so block ids stay valid
- any warning in the CLI response stops the run and is printed verbatim
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from qc_document import figure_section  # noqa: E402

IMG_RE = re.compile(r"<img\s+([^>]*?)/>")


def check_images(xml):
    """Refuse to write an <img> that has no local path / token / URL."""
    for attrs in IMG_RE.findall(xml):
        if not any(re.search(rf'{key}="[^"]+"', attrs) for key in ("path", "src", "href")):
            raise ValueError(f"图片缺少 path/src/href，写入会被降级：{attrs}")
    if "<p" in xml and re.search(r"<p[^>]*>\s*<p", xml):
        raise ValueError("检测到段落嵌套，block 内容会被重排")


def load_manifest(charts_dir):
    path = Path(charts_dir) / "chart_manifest.json"
    if not path.exists():
        raise ValueError(f"缺少 chart_manifest.json：{path}")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if manifest and manifest[0].get("status") == "failed":
        raise ValueError("图表生成失败，不能装配：" + manifest[0].get("reason", ""))
    created = [m for m in manifest if m.get("status") == "created"]
    numbers = [m.get("figure_no") for m in created]
    if numbers != list(range(1, len(created) + 1)):
        raise ValueError(f"图号不连续：{numbers}")
    return manifest


def plan(manifest, out_dir):
    created = sorted([m for m in manifest if m.get("status") == "created"],
                     key=lambda m: m["figure_no"])
    xml = figure_section(manifest)
    check_images(xml)
    out = Path(out_dir)
    (out / "figures.xml").write_text(xml, encoding="utf-8")
    summary = [{"figure_no": m["figure_no"], "name": m["name"], "file": m["file"],
                "layout": m.get("layout"), "pair": m.get("pair"),
                "interpretation": m.get("interpretation"),
                "display_scale": m.get("display_scale")} for m in created]
    (out / "figure_plan.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
    pairs = {}
    for m in created:
        if m.get("pair"):
            pairs.setdefault(m["pair"], []).append(m["figure_no"])
    return {"figures": len(created), "pairs": pairs, "bytes": len(xml)}


def execute(out_dir, doc, anchor, cli="lark-cli"):
    out = Path(out_dir)
    if not anchor:
        raise ValueError("--execute 需要 --anchor（插入位置前一个 block id）")
    content = f"@./figures.xml"
    cmd = [cli, "docs", "+update", "--doc", doc, "--command", "block_insert_after",
           "--block-id", anchor, "--content", content, "--as", "user"]
    result = subprocess.run(cmd, cwd=str(out), capture_output=True, text=True, encoding="utf-8")
    if result.returncode != 0:
        raise RuntimeError(f"lark-cli 失败：{result.stderr.strip() or result.stdout.strip()}")
    payload = json.loads(result.stdout)
    data = payload.get("data") or {}
    warnings = data.get("warnings") or payload.get("warnings") or []
    if warnings:
        raise RuntimeError("服务端返回警告，写入可能被降级，已停止：" + json.dumps(warnings, ensure_ascii=False))
    if data.get("result") != "success":
        raise RuntimeError("写入未成功：" + json.dumps(payload, ensure_ascii=False)[:800])
    return {"revision_id": (data.get("document") or {}).get("revision_id"),
            "updated_blocks": data.get("updated_blocks_count"),
            "new_block_ids": [b.get("block_id") for b in (data.get("document") or {}).get("new_blocks") or []]}


def apply_interpretations(manifest, interp_path):
    """Override manifest interpretation drafts with author-written analytical texts."""
    if not interp_path:
        return 0
    mapping = json.loads(Path(interp_path).read_text(encoding="utf-8-sig"))
    if not isinstance(mapping, dict):
        raise ValueError("--interpretations 须为 JSON 对象，键为图号（如 \"1\"）或 \"kind:site\"")
    applied = 0
    for m in manifest:
        if m.get("status") != "created":
            continue
        keys = [str(m.get("figure_no")), f"{m.get('kind')}:{m.get('site')}", str(m.get("name") or "")]
        for k in keys:
            if k in mapping and isinstance(mapping[k], str) and mapping[k].strip():
                m["interpretation"] = mapping[k].strip()
                applied += 1
                break
    return applied


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--charts", required=True, help="build 输出目录（含 chart_manifest.json）")
    parser.add_argument("--out", help="装配输出目录，默认同 --charts")
    parser.add_argument("--interpretations", help="可选：数据分析型图解 JSON（键为图号如 \"1\" 或 \"kind:site\"），覆盖默认底稿")
    parser.add_argument("--doc", help="飞书文档 URL 或 token，仅 --execute 需要")
    parser.add_argument("--anchor", help="插入位置前一个 block id，仅 --execute 需要")
    parser.add_argument("--execute", action="store_true", help="实际写入文档；默认只生成 XML")
    parser.add_argument("--lark-cli", default="lark-cli")
    args = parser.parse_args()
    out = args.out or args.charts
    manifest = load_manifest(args.charts)
    overridden = apply_interpretations(manifest, args.interpretations)
    info = plan(manifest, out)
    info["interpretations_overridden"] = overridden
    print(json.dumps({"plan": info, "out": str(out)}, ensure_ascii=False))
    if args.execute:
        print(json.dumps({"write": execute(out, args.doc, args.anchor, args.lark_cli)},
                         ensure_ascii=False))


if __name__ == "__main__":
    main()
