"""Deterministic report facts from uploaded Excel listings. No network or source writes."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import shutil
import tempfile
from collections import Counter, defaultdict
from datetime import datetime, date
from pathlib import Path
from qc_normalize import dose, normalize_records, resolve_group

VERSION = "3.7.2"
SITES = ("研究现场", "现场", "现场名称")
PROGRESS_FIELDS = {
    "dropout": {"分组", "访视阶段", "脱落/备注类型", "备注说明", "备注日期", "脱落日期", "死亡日期"},
    "vaccination": {"分组", "阶段", "剂次", "是否完成接种", "接种时间", "接种日期",
                    "预约日期", "截止日期", "未完成接种原因", "其他未接种原因说明", "接种备注"},
}
ROLES = {
    "screen": ("知情信息一览表", {"site": SITES, "screen": ("筛选号",)}),
    "enroll": ("入组信息一览表", {"site": SITES, "subject": ("研究号",), "group": ("分组",)}),
    "vaccination": ("接种信息一览表", {"site": SITES, "subject": ("研究号",), "dose": ("剂次",), "done": ("是否完成接种",)}),
    "dropout": ("脱落/备注信息一览表", {"site": SITES, "subject": ("研究号",), "kind": ("脱落/备注类型",)}),
    "ae": ("通用不良事件一览表", {"site": SITES, "subject": ("研究号",), "id": ("id",), "local_id": ("不良事件的ID",), "dose": ("发生剂次",), "solicited": ("征集性症状/体征",), "other": ("非征集性不良事件/SAE/AESI名称",), "minute30": ("是否发生在接种后30分钟内",), "grade": ("严重程度",)}),
    "lg_ae": ("留观不良事件一览表", {"site": SITES, "subject": ("研究号",), "id": ("id",), "solicited": ("征集性症状/体征",), "other": ("非征集性不良事件/SAE/AESI名称",), "minute30": ("是否发生在接种后30分钟内",)}),
    "sae": ("SAE一览表", {"site": SITES, "subject": ("研究号",), "id": ("sameId",), "report_type": ("报告类型",), "report_date": ("报告时间",), "created": ("创建时间",), "diagnosis": ("SAE的医学术语（诊断）",)}),
    "deviation": ("方案偏离一览表", {"kind": ("偏离类型",), "site": SITES, "subject": ("研究号",), "id": ("id",)}),
    "violation": ("方案违背一览表", {"kind": ("违背类型",), "site": SITES, "subject": ("研究号",), "id": ("id",)}),
}
SEVERITIES = ("严重", "中度", "轻微")
MATERIALS = ("SAE", "日记卡/联系卡", "EDC")


def txt(v):
    if v is None:
        return ""
    if isinstance(v, (date, datetime)):
        return v.isoformat(sep=" ") if isinstance(v, datetime) else v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip().replace("\u200b", "").replace("\ufeff", "")


def header(v):
    return re.sub(r"\s+", "", txt(v))


def dump(path, obj):
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")


def read_json(path, default=None):
    if not path:
        return default
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def new_dir(path):
    p = Path(path)
    if p.exists() and any(p.iterdir()):
        raise ValueError(f"输出目录非空，请使用新目录：{p}")
    p.mkdir(parents=True, exist_ok=True)
    return p


def prepare_core(input_dir, output_dir, prior_names=None, allow_multi=False):
    from openpyxl import load_workbook
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    records = {r: [] for r in ROLES}
    coverage = {r: {"tables": [], "errors": []} for r in ROLES}
    manifest, ignored = [], []
    paths = sorted(Path(input_dir).rglob("*.xlsx"))
    if not paths:
        raise ValueError("输入目录中没有xlsx文件")
    for path in paths:
        if path.name.startswith("~$"):
            continue
        raw = path.read_bytes()
        file = path.relative_to(input_dir).as_posix()
        manifest.append({"file": file, "sha256": hashlib.sha256(raw).hexdigest()})
        # Read values and formulas separately: formula caches are not assumed trustworthy.
        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=False)
        try:
            for ws in wb.worksheets:
                rows = ws.iter_rows()
                prefix = []
                for _ in range(min(12, ws.max_row or 12)):
                    try:
                        prefix.append(next(rows))
                    except StopIteration:
                        break
                title_values = {header(c.value) for rr in prefix[:2] for c in rr if c.value is not None}
                hits = [role for role, (title, _) in ROLES.items() if header(title) in title_values]
                if len(hits) != 1:
                    ignored.append({"file": file, "sheet": ws.title, "reason": "非所需报表标题"})
                    continue
                role = hits[0]
                spec = ROLES[role][1]
                table = {"file": file, "sheet": ws.title}
                coverage[role]["tables"].append(table)
                best = None
                for row_number, row in enumerate(prefix, 1):
                    mapping = {}
                    for field, aliases in spec.items():
                        indices = [i for i, c in enumerate(row) if header(c.value) in {header(a) for a in aliases}]
                        if len(indices) == 1:
                            mapping[field] = indices[0]
                    if best is None or len(mapping) > len(best[1]):
                        best = (row_number, mapping)
                hrow, mapping = best
                table["header_row"] = hrow
                table["columns"] = {k: i + 1 for k, i in mapping.items()}
                missing = sorted(set(spec) - set(mapping))
                if missing:
                    coverage[role]["errors"].append({**table, "missing_fields": missing})
                    continue
                import itertools
                for rn, row in enumerate(itertools.chain(prefix, rows), 1):
                    if rn <= hrow or all(c.value is None for c in row):
                        continue
                    vals = {k: txt(row[i].value) if i < len(row) else "" for k, i in mapping.items()}
                    # Export footers with no mapped content are not business rows.
                    if not any(vals.values()):
                        continue
                    ref = {"file": file, "sheet": ws.title, "row": rn}
                    formulas = [k for k, i in mapping.items() if i < len(row) and row[i].data_type == "f"]
                    if formulas:
                        coverage[role]["errors"].append({**ref, "formula_fields": formulas})
                    if role in {"dropout", "vaccination"}:
                        vals["progress_source"] = [
                            [txt(column.value), txt(cell.value)]
                            for column, cell in zip(prefix[hrow - 1], row)
                            if txt(column.value) in PROGRESS_FIELDS[role]
                        ]
                    records[role].append({**vals, "refs": [ref]})
        finally:
            wb.close()
    # Multiple copies/shards require an explicit choice instead of silently pooling.
    for role, cov in coverage.items():
        if not cov["tables"]:
            cov["errors"].append({"reason": "缺少该表"})
        if len(cov["tables"]) > 1 and not allow_multi:
            cov["errors"].append({"reason": "发现多个同角色表，请选定本批完整表后重新prepare"})
        cov["rows"] = len(records[role])
    names = defaultdict(list)
    for role in ("ae", "lg_ae"):
        for r in records[role]:
            for field in ("solicited", "other"):
                if r[field]:
                    names[r[field]].extend(r["refs"])
    seed = read_json(Path(__file__).with_name("ae_names.json"), {})
    if prior_names:
        previous = read_json(prior_names)
        if not isinstance(previous, dict) or any(not isinstance(k,str) or not isinstance(v,str) or not v.strip() for k,v in previous.items()):
            raise ValueError('既有AE名称映射须为非空名称字符串映射，不可含未处理项')
        seed.update(previous)
    name_map = {name: seed.get(name) for name in sorted(names)}
    prepared = {"version": VERSION, "manifest": manifest, "coverage": coverage, "records": records, "ignored": ignored}
    dump(out / "prepared.json", prepared)
    from qc_progress import dropout_evidence
    dump(out / "dropout_dose_review_template.json", dropout_evidence(records))
    from qc_sources import export_sources
    export_sources(input_dir,prepared,out)
    dump(out / "ae_names.json", name_map)
    dump(out / "name_sources.json", dict(names))
    dump(out / "input_check.json", {"coverage": coverage, "ignored": ignored})
    print(json.dumps({"prepared": str(out / "prepared.json"), "unmapped_names": sum(v is None for v in name_map.values()), "rows": {k: len(v) for k, v in records.items()}}, ensure_ascii=False))


def prepare(input_dir, output_dir, prior_names=None):
    out = Path(output_dir)
    if out.exists() and any(out.iterdir()):
        raise ValueError("输出目录非空，请使用新目录")
    out.mkdir(parents=True, exist_ok=True)
    from excel_normalize import has_legacy, normalize_directory, unsupported_excel_files
    root = Path(input_dir).resolve()
    norm_manifest = {"version": 1, "sources": [], "unsupported": []}
    scan_root = root
    if has_legacy(root):
        norm_dir = out / "_normalized_input"
        norm_manifest = normalize_directory(root, norm_dir)
        scan_root = norm_dir
    dump(out / "normalize_manifest.json", norm_manifest)

    discovery = Path(tempfile.mkdtemp(prefix="qc_discover_", dir=str(out.parent)))
    try:
        prepare_core(scan_root, discovery, prior_names, allow_multi=True)
        disc = read_json(discovery / "prepared.json")
    finally:
        shutil.rmtree(discovery, ignore_errors=True)

    multi, blocked = {}, {}
    for role, cov in disc["coverage"].items():
        real_errors = [e for e in cov.get("errors", [])
                       if e.get("reason") != "发现多个同角色表，请选定本批完整表后重新prepare"]
        if len(cov.get("tables", [])) > 1:
            if real_errors:
                blocked[role] = real_errors
            else:
                multi[role] = cov["tables"]

    if blocked:
        prepare_core(scan_root, out, prior_names, allow_multi=False)
        return
    if multi:
        merged_dir = out / "_merged_input"
        from excel_merge import build_merged_input
        merge_manifest = build_merged_input(scan_root, multi, disc["coverage"], merged_dir)
        dump(out / "merge_manifest.json", merge_manifest)
        prepare_core(merged_dir, out, prior_names, allow_multi=False)
    else:
        prepare_core(scan_root, out, prior_names, allow_multi=False)


def group_key(v, overrides):
    if v in overrides:
        p = overrides[v]
        if isinstance(p, list) and len(p) == 2 and all(isinstance(x, str) and x.strip() for x in p):
            return tuple(p)
        return None
    v = header(v)
    if v == "2月龄（第二部分）":
        return ("第二部分", "2月龄")
    if v.startswith("1A组："):
        return ("第一部分", "6岁")
    if v.startswith(("2A组：", "2B组：")):
        return ("第一部分", "18～24月龄")
    if v.startswith(tuple(f"3{x}组：" for x in "ABCDE")):
        return ("第一部分", "2月龄")
    if v == "3月龄":
        return ("第一部分", "3月龄")
    return None


def sort_date(v):
    try:
        return datetime.fromisoformat(txt(v).replace("/", "-").replace("Z", "+00:00")).isoformat()
    except ValueError:
        return ""


def analyze(prepared, names, settings=None, findings=None):
    settings = settings or {}
    issues, blocked, audit = [], set(), defaultdict(dict)

    def problem(metric, reason, refs=None, block=True):
        issues.append({"metric": metric, "reason": reason, "refs": refs or [], "blocks": block})
        if block:
            blocked.add(metric)

    role_metrics = {
        "screen": ["screened"], "enroll": ["enrolled", "enrollment_groups"],
        "vaccination": ["vaccinations", "ae_rates"], "dropout": ["dropouts"],
        "ae": ["ae_rates", "grade3"], "lg_ae": ["ae30"], "sae": ["sae_events", "sae_people"],
        "deviation": ["deviations"], "violation": ["violations"],
    }
    rec = normalize_records(prepared["records"])
    for role, metrics in role_metrics.items():
        if prepared["coverage"][role]["errors"]:
            for m in metrics:
                problem(m, f"{role}缺表、字段错误、公式或多表歧义", prepared["coverage"][role]["errors"])
    sites = set(settings.get("sites", []))
    for rows in rec.values():
        sites.update(r["site"] for r in rows if r["site"])
    if not sites:
        problem("all", "无法确定现场")

    def people(role, metric, keyfield, include=lambda r: True):
        data = defaultdict(lambda: defaultdict(list))
        for r in rec[role]:
            if not include(r):
                continue
            if not r["site"] or not r[keyfield]:
                problem(metric, "缺少现场或身份", r["refs"])
                continue
            data[r["site"]][r[keyfield]].extend(r["refs"])
        audit[metric] = {s: dict(v) for s, v in data.items()}
        return data

    screened = people("screen", "screened", "screen", lambda r: bool(r["screen"]))
    enrolled = people("enroll", "enrolled", "subject", lambda r: bool(r["subject"]))
    dropouts = people("dropout", "dropouts", "subject", lambda r: "脱落" in r["kind"])
    groups = defaultdict(lambda: defaultdict(set))
    subject_groups = {}
    subject_specific = {}
    group_definitions = {}
    overrides = settings.get("group_mapping", {})
    for r in rec["enroll"]:
        if not r["subject"]:
            continue
        definition = resolve_group(r['group'], settings)
        g = definition[1:] if definition else None
        key = (r["site"], r["subject"])
        if definition:
            code, part, age = definition
            if code in group_definitions and group_definitions[code] != (part, age):
                problem('enrollment_groups','同一具体组别对应不同部分或年龄',r['refs'])
            group_definitions[code] = (part, age)
        if not g or (key in subject_specific and subject_specific[key] != definition):
            problem("enrollment_groups", "未知或冲突的入组分组", r["refs"])
            continue
        subject_specific[key] = definition
        subject_groups[key] = g
        groups[r["site"]][g].add(r["subject"])
    audit["enrollment_groups"] = {s: {" / ".join(g): sorted(ids) for g, ids in d.items()} for s, d in groups.items()}
    audit['subject_groups'] = [dict(site=s, subject=sub, group=g, part=p, age=a) for (s, sub), (g,p,a) in sorted(subject_specific.items())]
    if "enrolled" in blocked:
        blocked.add("enrollment_groups")
    vaccinations = defaultdict(lambda: defaultdict(set))
    vaccination_refs = defaultdict(list)
    doses = set()
    for r in rec["vaccination"]:
        d = dose(r["dose"])
        if d:
            doses.add(d)
        if r["done"] not in ("是", "否", ""):
            problem("vaccinations", "无法识别的接种状态", r["refs"])
        if r["done"] != "是":
            continue
        if not r["site"] or not r["subject"] or not d:
            problem("vaccinations", "已接种记录缺少现场、研究号或有效剂次", r["refs"])
            continue
        vaccinations[r["site"]][d].add(r["subject"])
        vaccination_refs["|".join((r["site"], r["subject"], d))].extend(r["refs"])
    audit["vaccinations"] = dict(vaccination_refs)

    def events(role, metrics):
        unique = {}
        for r in rec[role]:
            if not all(r.get(k) for k in ("site", "subject", "id")):
                for m in metrics:
                    problem(m, "事件缺少现场、研究号或技术id", r["refs"])
                continue
            eid = r["id"]
            if eid in unique:
                prior = unique[eid]
                if {k: v for k, v in prior.items() if k != "refs"} != {k: v for k, v in r.items() if k != "refs"}:
                    for m in metrics:
                        problem(m, "同一技术id记录冲突", prior["refs"] + r["refs"])
                else:
                    prior["refs"] += r["refs"]
            else:
                unique[eid] = {**r, "refs": list(r["refs"])}
        audit[role + "_events"] = unique
        return list(unique.values())

    ae = events("ae", ["ae_rates", "grade3"])
    ae_people = defaultdict(lambda: defaultdict(set))
    ae30 = defaultdict(Counter)
    grade3 = Counter()
    for r in ae:
        s, d = r["site"], dose(r["dose"])
        raw_name = r["solicited"] or r["other"]
        audit["ae_names"][r["id"]] = {"raw": raw_name, "name": names.get(raw_name), "refs": r["refs"]}
        if not d or r["subject"] not in vaccinations[s][d]:
            problem("ae_rates", "AE发生剂次无效或找不到对应实际接种记录", r["refs"])
        else:
            ae_people[s][d].add(r["subject"])
        if r["grade"] == "3级":
            grade3[s] += 1
        elif r["grade"] not in ("1级", "2级", "4级", "5级"):
            problem("grade3", "严重程度缺失或无法识别", r["refs"])
    audit["ae_rate_people"] = {s: {d: sorted(ids) for d, ids in ds.items()} for s, ds in ae_people.items()}
    if "vaccinations" in blocked:
        blocked.add("ae_rates")

    # The progress-detail 30-minute AE table and its composition chart use the
    # observation listing only. A missing or malformed table leaves this metric blank;
    # it must not be replaced by records from the generic AE table.
    lg_cov = prepared.get("coverage", {}).get("lg_ae", {})
    lg_tables = lg_cov.get("tables") or []
    lg_ready = len(lg_tables) == 1 and not lg_cov.get("errors")
    source = lg_tables[0] if lg_tables else {}
    ae30_source = {"role": "lg_ae", "file": source.get("file"), "sheet": source.get("sheet"), "reason": "observation"}
    if lg_ready:
        ae30_rows = events("lg_ae", ["ae30"])
    else:
        ae30_rows = []
    audit["ae30_source"] = ae30_source
    included30 = {}
    if "ae30" not in blocked:
        for r in ae30_rows:
            if r["minute30"] != "是":
                if r["minute30"] not in ("否", ""):
                    problem("ae30", "无法识别的30分钟标记", r["refs"])
                continue
            raw = r["solicited"] or r["other"]
            audit.setdefault("ae30_names", {})[r["id"]] = {"raw": raw, "name": names.get(raw), "refs": r["refs"]}
            if not raw or (r["solicited"] and r["other"] and r["solicited"] != r["other"]):
                problem("ae30", "AE名称缺失或两个名称字段冲突", r["refs"])
                continue
            name = names.get(raw)
            if not isinstance(name, str) or not name.strip():
                problem("ae30", f"缺少名称映射：{raw}", r["refs"])
                continue
            ae30[r["site"]][name.strip()] += 1
            included30[r["id"]] = r
    audit["ae30_events"] = included30

    sae_events, sae_people = Counter(), defaultdict(set)
    sae_by_id = defaultdict(list)
    for r in rec["sae"]:
        if not all(r[k] for k in ("id", "site", "subject")):
            for m in ("sae_events", "sae_people"):
                problem(m, "SAE缺少sameId或身份", r["refs"])
        else:
            sae_by_id[r["id"]].append(r)
    for eid, reports in sae_by_id.items():
        identities = {(r["site"], r["subject"]) for r in reports}
        if len(identities) != 1:
            for m in ("sae_events", "sae_people"):
                problem(m, "同sameId对应多个身份", [x for r in reports for x in r["refs"]])
            continue
        s, sub = next(iter(identities))
        sae_events[s] += 1
        sae_people[s].add(sub)
        valid = all(sort_date(r["report_date"]) for r in reports)
        ranked = sorted(reports, key=lambda r: (sort_date(r["report_date"]), sort_date(r["created"])))
        last = ranked[-1]
        tied = [r for r in reports if (sort_date(r["report_date"]), sort_date(r["created"])) == (sort_date(last["report_date"]), sort_date(last["created"]))]
        if not valid or len({(r["diagnosis"], r["report_type"]) for r in tied}) > 1:
            problem("sae_description", "无法唯一确定最新SAE描述，事件数仍按sameId统计", [x for r in reports for x in r["refs"]], False)
            latest = None
        else:
            latest = last
        audit["sae_events"][eid] = {"reports": reports, "latest": latest}
    counts = {}
    for role, m in (("deviation", "deviations"), ("violation", "violations")):
        counts[m] = Counter(r["site"] for r in events(role, [m]))

    plans = {}
    for p in settings.get("plans", []):
        key = (p.get("site"), p.get("part"), p.get("age"))
        n = p.get("planned")
        if not all(isinstance(k, str) and k for k in key) or type(n) is not int or n < 0 or not p.get("source") or key in plans:
            problem("plans", "计划数据缺来源、键重复或人数无效")
            continue
        plans[key] = n
        sites.add(key[0])
    if "plans" in blocked:
        plans = {}
    all_doses = sorted(doses, key=int)
    result = {"version": VERSION, "display": settings.get("display", {}), "sites": {}, "doses": all_doses}
    result["ae30_source"] = ae30_source
    result['chart_settings'] = settings.get('charts', {})
    for s in sorted(sites):
        value = lambda m, v: None if m in blocked else v
        strata = sorted(set(groups[s]) | {(p, a) for ss, p, a in plans if ss == s})
        group_rows = []
        for part, age in strata:
            actual = value("enrollment_groups", len(groups[s][(part, age)]))
            target = plans.get((s, part, age))
            group_rows.append({"part": part, "age": age, "enrolled": actual, "planned": target,
                               "remaining": max(target - actual, 0) if actual is not None and target is not None else None})
        total_plan = sum(x["planned"] for x in group_rows) if "enrollment_groups" not in blocked and group_rows and all(x["planned"] is not None for x in group_rows) else None
        en = value("enrolled", len(enrolled[s]))
        result["sites"][s] = {
            "screened": value("screened", len(screened[s])), "enrolled": en,
            "enrollment_groups": value("enrollment_groups", group_rows), "planned": total_plan,
            "enrollment_pct": round(en / total_plan * 100, 2) if en is not None and total_plan else None,
            "dropouts": value("dropouts", len(dropouts[s])),
            "vaccinations": value("vaccinations", {d: len(vaccinations[s][d]) for d in all_doses}),
            "ae30": value("ae30", dict(sorted(ae30[s].items()))),
            "grade3": value("grade3", grade3[s]),
            "sae_events": value("sae_events", sae_events[s]), "sae_people": value("sae_people", len(sae_people[s])),
            "deviations": value("deviations", counts["deviations"][s]),
            "violations": value("violations", counts["violations"][s]),
            "ae_rates": value("ae_rates", [{"dose": d, "n": len(ae_people[s][d]), "N": len(vaccinations[s][d]),
                "pct": round(100 * len(ae_people[s][d]) / len(vaccinations[s][d]), 2) if vaccinations[s][d] else None} for d in all_doses]),
            "issues": None,
        }
    apply_findings(result, findings, issues, audit)
    from qc_extended import enrich
    enrich(result, rec, audit, settings, blocked, issues)
    from qc_revision import extend
    extend(result, rec, audit, settings, blocked, issues)
    from qc_progress import add_progress
    add_progress(result, rec, audit, settings, blocked, issues)
    # Totals must use final site facts, after project plans and all extensions.
    for metric in ('screened','enrolled','planned','dropouts','grade3','grade3_people','sae_people','sae_events','deviations','violations'):
        values = [data.get(metric) for data in result['sites'].values()]
        result['totals'][metric] = sum(values) if values and all(v is not None for v in values) else None
    from qc_extended import pct
    result['totals']['enrollment_pct'] = pct(result['totals']['enrolled'], result['totals']['planned'])
    blocked.update(item['metric'] for item in issues if item.get('blocks'))
    result["blocked_metrics"] = sorted(blocked)
    from qc_reconcile import reconcile
    result['reconciliation'] = reconcile(result, audit)
    return result, issues, dict(audit)


def apply_findings(result, findings, issues, audit):
    if findings is None:
        issues.append({"metric": "issues", "reason": "未提供最终问题清单；问题栏目留空", "blocks": True, "refs": []})
        return
    if not isinstance(findings, dict) or not isinstance(findings.get("records"), list) or not isinstance(findings.get("covered_sites"), list):
        raise ValueError("问题清单必须包含records和covered_sites")
    if not findings.get("source"):
        raise ValueError("问题清单必须有source")
    covered = set(findings["covered_sites"])
    by_site, seen, bad = defaultdict(list), {}, set()
    for r in findings["records"]:
        s, rid = r.get("site"), r.get("id")
        if not s or not rid or s not in covered or not r.get("source"):
            raise ValueError("每条问题须有site、id、source，且现场属于covered_sites")
        key = (s, r.get("table", ""), str(rid))
        if key in seen:
            if seen[key] != r:
                bad.add(s)
            continue
        seen[key] = r
        if not isinstance(r.get("include", True), bool):
            raise ValueError("include须为布尔值")
        if not r.get("include", True) or r.get("severity") == "建议":
            continue
        if r.get("severity") not in SEVERITIES:
            bad.add(s)
        by_site[s].append(r)
    for s in sorted(covered):
        if s not in result["sites"]:
            # A finding-only site must not fabricate clinical zeros.
            result["sites"][s] = {k: None for k in ("screened", "enrolled", "enrollment_groups", "planned", "enrollment_pct", "dropouts", "vaccinations", "ae30", "grade3", "sae_events", "sae_people", "deviations", "violations", "ae_rates", "issues")}
        if s in bad:
            issues.append({"metric": "issues", "reason": f"{s}问题重复冲突或程度不明", "blocks": True, "refs": []})
            continue
        rr = by_site[s]
        severity = {k: sum(r["severity"] == k for r in rr) for k in SEVERITIES}
        # Copy the actual single-select 问题类别 value; never reclassify by prose.
        categories = Counter(r["category"].strip() if isinstance(r.get("category"), str) and r["category"].strip() else "未填写问题类别" for r in rr)
        if categories.get("未填写问题类别"):
            issues.append({"metric": "issue_categories", "reason": f"{s}有问题缺少原表问题类别，单独列示，不自动归类", "blocks": False, "refs": []})
        materials = {m: {k: sum(r.get("material") == m and r["severity"] == k for r in rr) for k in SEVERITIES} for m in MATERIALS}
        if any(r.get("material") not in MATERIALS for r in rr):
            materials = None
            issues.append({"metric": "issue_materials", "reason": f"{s}有问题未确认资料类型，交叉统计留空", "blocks": True, "refs": []})
        focused = None
        if findings.get("focus_definition") and all(type(r.get("focus")) is bool for r in rr):
            focused = {"total": sum(r["focus"] for r in rr), "severity": {k: sum(r["focus"] and r["severity"] == k for r in rr) for k in SEVERITIES}}
        result["sites"][s]["issues"] = {"total": len(rr), "severity": severity, "categories": dict(categories), "materials": materials, "focus": focused, "link": findings.get("site_links", {}).get(s)}
        audit["findings"][s] = rr


def build(args):
    prepared = read_json(args.prepared)
    if prepared.get("version") != VERSION:
        raise ValueError("prepared版本不一致，请重新prepare")
    names = read_json(args.names, {})
    if not isinstance(names, dict):
        raise ValueError("名称映射须为JSON对象")
    settings = read_json(args.settings, {})
    findings = read_json(args.findings)
    out = new_dir(args.out)
    result, checks, audit = analyze(prepared, names, settings, findings)
    provenance = {"version": VERSION, "input_manifest": prepared["manifest"], "prepared_sha256": hashlib.sha256(Path(args.prepared).read_bytes()).hexdigest()}
    for label, path in (("names", args.names), ("settings", args.settings), ("findings", args.findings)):
        provenance[label + "_sha256"] = hashlib.sha256(Path(path).read_bytes()).hexdigest() if path else None
    dump(out / "summary.json", result)
    dump(out / "checks.json", checks)
    dump(out / "audit.json", audit)
    dump(out / "run_manifest.json", provenance)
    dump(out / "ae_names_used.json", names)
    # Fixed facts packet for the writer; only business data, null means leave blank.
    dump(out / "report_facts.json", result)
    from qc_extended import export_details
    export_details(out, prepared, audit, result)
    from qc_revision import export_table
    export_table(out, result)
    from qc_document import export_document_parts
    export_document_parts(out, result)
    from qc_filtered import export_filtered
    export_filtered(prepared,Path(args.prepared).parent,out,result['doses'],(result.get('ae30_source') or {}).get('role'))
    if not args.no_charts:
        from qc_charts import render
        render(result, out, args.font)
    print(json.dumps({"output": str(out), "blocked_metrics": result["blocked_metrics"], "checks": len(checks)}, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prepare", help="读取Excel并固定数据、提取待归类名称")
    p.add_argument("--input", required=True)
    p.add_argument("--out", required=True)
    p.add_argument('--prior-names', help='上批已确认的ae_names_used.json，沿用名称映射')
    b = sub.add_parser("build", help="从固定数据和名称映射统计并绘图")
    b.add_argument("--prepared", required=True)
    b.add_argument("--names", required=True)
    b.add_argument("--settings")
    b.add_argument("--findings")
    b.add_argument("--out", required=True)
    b.add_argument("--font", help="本地中文字体文件路径")
    b.add_argument("--no-charts", action="store_true", help="仅核对统计；不视为完成图表交付")
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            prepare(args.input, args.out, args.prior_names)
        else:
            build(args)
    except Exception as exc:
        parser.exit(1, f"失败：{exc}\n")


if __name__ == "__main__":
    main()
