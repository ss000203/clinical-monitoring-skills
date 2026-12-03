"""Layer 2B (Focused Subject Timeline, Auto-Deterministic Decisions & Maker-Checker Workbook Generator):
1. Pre-populates auto_decisions.json for all deterministic Type-A tasks (Rules 02, 18, 19, 20 without conflicting notes) and L2 batch_excludes so the LLM never wastes time or rewrites card drafts.
2. Generates a single focused initial_review_workbook.md (<30k chars) for the Initial Review Agent containing only the ~35-50 true medical/pharmacy L1 tasks with focused Subject Timelines."""
from collections import defaultdict
import json

from ingest import event_name, label, write_json

AUTO_DRAFT_RULES = {'02', '18', '19', '20'}


def can_auto_decide_task(task, rows_by_id):
    """Return True if a Type-A task has deterministic draft_findings and no non-empty note requiring semantic exemption review."""
    if task.get('tier') != 'L1' or task['rule'] not in AUTO_DRAFT_RULES:
        return False
    facts = task.get('facts') or {}
    drafts = facts.get('draft_findings') or []
    if not drafts:
        return False
    if task['rule'] in ('19', '20'):
        return True
    # For Rule 02 and Rule 18, auto-decide when note is empty (or already accounted for)
    r0 = rows_by_id.get(task['focus'][0]) if task.get('focus') else None
    note = ((r0['fields'].get('备注', '') if r0 else '') or facts.get('note', '') or '').strip()
    return not note


def build_auto_decisions(run_id, tasks, batches, rows_by_id):
    """Build auto_decisions.json containing deterministic Type-A decisions and default L2 batch_excludes."""
    auto_decisions = []
    auto_task_ids = set()
    for t in tasks:
        if not can_auto_decide_task(t, rows_by_id):
            continue
        drafts = t['facts']['draft_findings']
        findings = []
        for d in drafts:
            findings.append({
                'catalog_key': d['catalog_key'],
                'issue_key': d['issue_key'],
                'description': d['draft_description'],
                'evidence': list(t['focus']),
                'severity': d.get('default_severity', '轻微'),
                'severity_reason': f'按标准问题字典 {d["catalog_key"]} 基准程度确定性赋值',
                'clauses': list(d.get('default_clauses') or []),
            })
        auto_decisions.append({
            'task_id': t['task_id'],
            'status': '保留',
            'reason': f'规则{t["rule"]}确定性核查命中且无备注豁免说明，直接采纳标准草稿',
            'evidence': list(t['focus']),
            'findings': findings,
        })
        auto_task_ids.add(t['task_id'])

    l2_excludes = [
        {
            'batch_id': bid,
            'reason': f'规则{bmeta["rule"]} L2常规记录经临床语义预筛与紧凑表扫描未见异常，统一排除',
        }
        for bid, bmeta in sorted(batches.items())
        if bmeta.get('allow_batch_exclude')
    ]
    return {
        'run_id': run_id,
        'auto_decided_count': len(auto_decisions),
        'auto_task_ids': sorted(auto_task_ids),
        'decisions': auto_decisions,
        'batch_excludes': l2_excludes,
    }


def build_subject_timeline_summary(subject, subj_info, rows_by_id, active_rules=None):
    """Build a focused 1-page longitudinal profile of a subject tailored to the active L1 rules."""
    rec_ids_by_role = (subj_info or {}).get('records') or {}
    site = (subj_info or {}).get('site', '')
    active_rules = set(active_rules or [])
    need_meds = not active_rules or bool(active_rules & {'04', '05', '07', '09', '10', '11', '12', '15'})
    need_fae_sae = not active_rules or bool(active_rules & {'04', '05', '08', '15', '17'})

    def _recs(role):
        return [rows_by_id[rid] for rid in rec_ids_by_role.get(role, []) if rid in rows_by_id]

    icf_recs = _recs('icf')
    enrol_recs = _recs('enrol')
    dob = next((r['fields'].get('出生日期', '') for r in enrol_recs + icf_recs if r['fields'].get('出生日期')), '')
    sex = next((r['fields'].get('性别', '') for r in enrol_recs + icf_recs + _recs('ae') if r['fields'].get('性别')), '')
    group_name = next((r['fields'].get('分组', '') for r in enrol_recs + _recs('ae') + _recs('med') if r['fields'].get('分组')), '')

    vacs = []
    for r in _recs('vac'):
        f = r['fields']
        vacs.append(f'第{f.get("剂次", "?")}剂:{f.get("接种时间", "")}({label(f.get("是否完成接种", ""))})')

    aes = []
    for r in _recs('ae'):
        f = r['fields']
        nm = event_name(r)
        extra = []
        if f.get('最高体温（℃）'):
            extra.append(f'体温={f["最高体温（℃）"]}℃')
        if f.get('最大直径（mm）'):
            extra.append(f'直径={f["最大直径（mm）"]}mm')
        if f.get('发生频率（次/天）'):
            extra.append(f'频率={f["发生频率（次/天）"]}次/天')
        if f.get('详细描述'):
            extra.append(f'描述={f["详细描述"]}')
        if f.get('备注'):
            extra.append(f'备注={f["备注"]}')
        ext_s = f' [{"; ".join(extra)}]' if extra else ''
        aes.append(
            f'rid={r["rid"]} | ID={f.get("不良事件的ID", "")} | {nm} | {f.get("开始日期", "")}~{f.get("结束日期", "")} | '
            f'{f.get("严重程度", "")} | {label(f.get("治疗情况", ""))} | {label(f.get("相关性", ""))} | '
            f'转归:{label(f.get("转归", ""))} | SAE:{label(f.get("是否为严重不良事件（SAE）", ""))}{ext_s}'
        )

    meds = []
    if need_meds:
        for r in _recs('med'):
            f = r['fields']
            rd = f.get('其他给药途径', '') or f.get('若“其他”，请说明', '')
            route_s = f'{label(f.get("给药途径", ""))}({rd})' if rd else label(f.get('给药途径', ''))
            note_s = f' [备注:{f["备注"]}]' if f.get('备注') else ''
            meds.append(
                f'rid={r["rid"]} | {f.get("药物通用名称", "")} | {f.get("剂量/次", "")} × {f.get("频次（次/天）", "")}次/天 | {route_s} | '
                f'{f.get("开始日期", "")}~{f.get("结束日期", "")}(持续:{label(f.get("是否持续", ""))}) | '
                f'适应症:{f.get("适应症", "")} | 关联AE:{f.get("相关不良事件编号", "")}{note_s}'
            )

    saes = []
    faes = []
    if need_fae_sae:
        for r in _recs('sae_context'):
            f = r['fields']
            saes.append(
                f'rid={r["rid"]} | {f.get("报告类型", "")} | 诊断:{f.get("SAE的医学术语（诊断）", "")} | '
                f'{f.get("SAE发生时间", "")}~{f.get("SAE结束日期", "")}'
            )
        for r in _recs('fae'):
            f = r['fields']
            faes.append(
                f'rid={r["rid"]} | 第{f.get("剂次", "")}剂 | {f.get("开始日期", "")} | {f.get("症状", "")} {f.get("详细描述/诊断", "")} | {f.get("严重程度", "")}'
            )

    return {
        'subject': subject,
        'site': site,
        'dob': dob,
        'sex': sex,
        'group': group_name,
        'vaccinations': vacs,
        'aes': aes,
        'medications': meds,
        'saes': saes,
        'followup_aes': faes,
    }


def format_subject_timeline_md(profile):
    lines = [
        f'### 受试者 {profile["subject"]}（现场：{profile["site"] or "待核"} | 性别：{profile["sex"] or "-"} | 出生：{profile["dob"] or "-"}）',
        f'- **接种**：{" → ".join(profile["vaccinations"]) if profile["vaccinations"] else "无接种记录"}',
    ]
    if profile['aes']:
        lines.append('- **通用AE**：')
        for item in profile['aes']:
            lines.append(f'  - `{item}`')
    if profile['medications']:
        lines.append('- **合并用药**：')
        for item in profile['medications']:
            lines.append(f'  - `{item}`')
    if profile['saes']:
        lines.append('- **SAE报告**：' + ' ； '.join(f'`{x}`' for x in profile['saes']))
    if profile['followup_aes']:
        lines.append('- **随访AE**：' + ' ； '.join(f'`{x}`' for x in profile['followup_aes'][:8]))
    return '\n'.join(lines)


def write_subagent_workbooks(out_dir, run_id, subjects, tasks, batches, rows_by_id):
    """Write auto_decisions.json (for 100+ deterministic Type-A tasks) and a single compact initial_review_workbook.md for the ~35-50 manual L1 tasks."""
    wb_dir = out_dir / 'workbooks'
    wb_dir.mkdir(exist_ok=True)
    prof_dir = out_dir / 'profiles'
    prof_dir.mkdir(exist_ok=True)

    auto_bundle = build_auto_decisions(run_id, tasks, batches, rows_by_id)
    write_json(out_dir / 'auto_decisions.json', {
        'run_id': run_id,
        'decisions': auto_bundle['decisions'],
        'batch_excludes': auto_bundle['batch_excludes'],
    })
    auto_tids = set(auto_bundle['auto_task_ids'])

    manual_l1_tasks = [t for t in tasks if t['tier'] == 'L1' and t['task_id'] not in auto_tids]
    by_subj = defaultdict(list)
    for t in manual_l1_tasks:
        by_subj[t['subject']].append(t)

    profiles_map = {}
    wb_md = [
        '# 初审智能体工作包（Initial Review Workbook — 仅含需医学/语义判断的 L1 任务）',
        '',
        f'- **Run ID**: `{run_id}`',
        f'- **已由脚本自动固化到 `auto_decisions.json` 的确定性 L1 任务（规则 02/18/19/20）**: **{len(auto_tids)}** 条（初审无需重复手写！）',
        f'- **需初审智能体逐条判定的医学/药学 L1 任务**: **{len(manual_l1_tasks)}** 条（涉及 {len(by_subj)} 名受试者）',
        f'- **输出文件**: 请将这 **{len(manual_l1_tasks)}** 条任务的判定结果保存为 `medical_decisions.json`（格式：`{{"run_id": "{run_id}", "decisions": [...]}}`）',
        '',
        '## 关键判定红线（违者将被 `monitor.py audit` 符号反查硬阻断）',
        '1. **规则 17（SAE一览表 → 通用AE表）**：若通用不良事件一览表**无对应事件记录**（`ae_same_event` 为空），**必须**使用 `catalog_key: "17_ae_not_recorded"`（标签：`AE未记录`，条款：`AE/SAE记录完整性待核实`），**严禁使用 `SAE未标记`**！仅当通用AE表已录该事件但“是否为SAE”填“否”时才用 `SAE未标记`。任务 `facts.recommended_catalog_key` 与 `facts.draft_findings` 已直接给出推荐草稿，核对无误可直接采纳！',
        '2. **规则 09（合并用药）**：干扰素剂量单位写 `300万IU` / `60万IU` / `300万iu` 属中国临床标准规范写法，**严禁报错**；仅拼音缩写 `150wiu`才报 `09_med_unit_error`！',
        '3. **规则 11（治疗与用药）**：同受试者同一次住院的伴随症状已在 L0 归并，仅对主诊断（按实际严重程度复核）提报 1 条。',
        '',
        '---',
        '',
    ]

    all_profiles_md = ['# L1 重点受试者纵向医学画像汇总', '']
    for subj in sorted(by_subj):
        stasks = by_subj[subj]
        active_rules = {t['rule'] for t in stasks}
        prof = build_subject_timeline_summary(subj, subjects.get(subj, {}), rows_by_id, active_rules=active_rules)
        profiles_map[subj] = prof
        prof_txt = format_subject_timeline_md(prof)
        all_profiles_md.append(prof_txt)
        all_profiles_md.append('')

        wb_md.append(prof_txt)
        wb_md.append('')
        wb_md.append(f'#### 待判定 L1 任务（受试者 `{subj}`，共 {len(stasks)} 条）：')
        for t in stasks:
            f_compact = {
                k: v for k, v in t['facts'].items()
                if k not in ('vaccinations', 'same_drug_records', 'window_records', 'sae_current', 'report_rids', 'report_types')
            }
            wb_md.append(
                f'- **`{t["task_id"]}` | 规则 {t["rule"]}（{t["title"]}） | focus=`{t["focus"]}`**：\n'
                f'  `{json.dumps(f_compact, ensure_ascii=False)[:480]}`'
            )
        wb_md.append('')
        wb_md.append('---')
        wb_md.append('')

    (prof_dir / 'timelines_L1.md').write_text('\n'.join(all_profiles_md) + '\n', encoding='utf-8')
    (prof_dir / 'timelines_L1.json').write_text(
        json.dumps({'run_id': run_id, 'profiles': profiles_map}, ensure_ascii=False, indent=2) + '\n',
        encoding='utf-8',
    )
    (wb_dir / 'initial_review_workbook.md').write_text('\n'.join(wb_md) + '\n', encoding='utf-8')
    write_json(wb_dir / 'initial_review_workbook.json', {
        'run_id': run_id,
        'auto_decided_count': len(auto_tids),
        'manual_l1_count': len(manual_l1_tasks),
        'manual_l1_tasks': manual_l1_tasks,
    })

    manifest = {
        'run_id': run_id,
        'architecture': 'maker_checker_v3.1',
        'auto_decisions_file': 'auto_decisions.json',
        'auto_decided_l1_count': len(auto_tids),
        'manual_l1_count': len(manual_l1_tasks),
        'manual_l1_task_ids': [t['task_id'] for t in manual_l1_tasks],
        'initial_review_workbook_md': 'workbooks/initial_review_workbook.md',
        'initial_review_workbook_json': 'workbooks/initial_review_workbook.json',
        'expected_medical_decisions_file': 'medical_decisions.json',
    }
    write_json(wb_dir / 'dispatch_manifest.json', manifest)
    return manifest
