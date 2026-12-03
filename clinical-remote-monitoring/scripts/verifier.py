"""Layer 4 (Symbolic Fact Veto & Red-Team Challenge Pack Generator):
1. Deterministically cross-checks every finding's factual claims against raw source records (blocking negative hallucinations, date-dose swaps, and clinical KB violations).
2. Reverse-joins retained findings with full raw Excel fields and Subject Timelines to produce challenge_pack.md for Doubao's independent Red-Team Critic Subagent."""
import json
from pathlib import Path
import re

from clinical_tagger import is_lab_abnormality_ae, is_routine_supplement
from ingest import digest, label, write_json
from timeline import build_subject_timeline_summary, format_subject_timeline_md

TYPE_B_RULES = {'01', '04', '05', '06', '07', '09', '10', '11', '12', '14', '15', '16', '17'}


def _norm_mmdd(date_str):
    s = (date_str or '').strip()
    m = re.match(r'^\d{4}-(\d{2}-\d{2})', s)
    return m.group(1) if m else s


def symbolic_fact_veto(task, finding, rows_by_id):
    """Return a list of hard factual contradiction errors between finding['description'] and source facts/records."""
    rule = task['rule']
    facts = task.get('facts') or {}
    desc = (finding.get('description') or '').strip()
    focus_recs = [rows_by_id[rid] for rid in (task.get('focus') or []) if rid in rows_by_id]
    f0 = focus_recs[0]['fields'] if focus_recs else {}
    errors = []

    # 1. Rule 04: Negative hallucination & direct numeric/composite support veto
    if rule == '04':
        freq = facts.get('recorded_frequency_per_day')
        if freq is None and f0.get('发生频率（次/天）'):
            freq = f0.get('发生频率（次/天）')
        temp = facts.get('temperature') or f0.get('最高体温（℃）')
        diam = facts.get('diameter_cm') or f0.get('最大直径（mm）')

        if freq and re.search(r'未记(?:录)?[^。；]{0,10}(?:呕吐|腹泻|发生)?次数', desc):
            errors.append(f'符号反查阻断（规则04）：描述声称“未记次数”，但源记录已明确填写 发生频率（次/天）={freq}')
        if temp and re.search(r'未记(?:录)?[^。；]{0,10}体温', desc):
            errors.append(f'符号反查阻断（规则04）：描述声称“未记体温”，但源记录已明确填写 最高体温（℃）={temp}')
        if diam and re.search(r'未记(?:录)?[^。；]{0,10}直径', desc):
            errors.append(f'符号反查阻断（规则04）：描述声称“未记直径”，但源记录已明确填写 直径={diam}')
        if facts.get('numeric_supports_grade') and not (finding.get('override_reason') or '').strip():
            errors.append(
                f'符号反查阻断（规则04）：源记录客观数值已直接满足该分级标准（{facts.get("grade_evidence_summary")}），不得提报分级依据不足'
            )

    # 2. Rule 05: False 'no treatment/diagnostic medication' claim veto
    if rule == '05':
        linked_meds = facts.get('linked_treatment_medications') or []
        if linked_meds and re.search(r'无针对该症状的[^。；]{0,10}用药|无[^。；]{0,8}(?:诊断|治疗)用药', desc):
            med_names = '、'.join(m.get('name', '') for m in linked_meds if m.get('name'))
            errors.append(
                f'符号反查阻断（规则05）：描述声称“无针对该症状的用药”，但合并用药一览表已明确关联治疗用药：{med_names}'
            )

    # 3. Rule 09 & 10: Micro-pump route veto, routine supplement veto, and date-dose swap veto
    if rule in ('09', '10'):
        route_detail = (facts.get('route_detail') or f0.get('其他给药途径') or f0.get('若“其他”，请说明') or '').strip()
        if route_detail and re.search(r'微量泵入|微泵|泵入|静滴|静推|静脉', route_detail):
            if re.search(r'未见静脉给药|均记为[“"]?其他[”"]?(?:，|。|；)', desc):
                errors.append(
                    f'符号反查阻断（规则09）：描述声称“记为其他、未见静脉给药”，但源记录已填写 其他给药途径=“{route_detail}”'
                )

        if rule == '09':
            raw_dose = (facts.get('dose') or f0.get('剂量/次') or '').strip()
            if (
                re.search(r'万\s*(?:IU|iu|单位)', desc)
                and re.search(r'单位错误|非规范|不规范|应为', desc)
                and not re.search(r'wiu', raw_dose, re.IGNORECASE)
            ):
                errors.append(
                    '符号反查阻断（规则09）：“万IU / 万单位”属中国药典及干扰素临床标准规范效价单位，不得作为剂量单位错误提报（仅“wiu”等拼音缩写才属非规范单位）'
                )

        if rule == '10':
            med_info = facts.get('medication') or {}
            dname = med_info.get('name') or f0.get('药物通用名称', '')
            if is_routine_supplement(dname) and re.search(r'结束日期缺失|实际停药时间', desc) and not (finding.get('override_reason') or '').strip():
                errors.append(
                    f'符号反查阻断（规则10）：“{dname}”属婴幼儿常规长期营养补充剂，持续使用无结束日期属临床正常，不得催填停药时间'
                )

        # Date-dose cross-swap check against same_drug_records
        same_recs = facts.get('same_drug_records') or []
        if len(same_recs) >= 2:
            date_to_doses = {}
            all_doses = set()
            for sr in same_recs:
                st = (sr.get('start') or '').strip()
                ds = re.sub(r'\s+', '', (sr.get('dose') or '').strip()).lower()
                if st and ds:
                    all_doses.add(ds)
                    for key_d in (st, _norm_mmdd(st)):
                        date_to_doses.setdefault(key_d, set()).add(ds)
            # Look for explicit date + dose pairings in description like "06-05单次剂量记为“0.08g”" or "06-07为3ml"
            pairs = re.findall(
                r'(\d{4}-\d{2}-\d{2}|\d{2}-\d{2})[^，。；\d]{0,16}?[“"]?(\d+(?:\.\d+)?\s*(?:ml|g|mg|iu|wiu|包|袋|支|片|粒))[”"]?',
                desc,
                re.IGNORECASE,
            )
            for cited_date, cited_dose in pairs:
                cd_norm = re.sub(r'\s+', '', cited_dose).lower()
                if cited_date in date_to_doses and cd_norm not in date_to_doses[cited_date] and cd_norm in all_doses:
                    actual_str = '/'.join(sorted(date_to_doses[cited_date]))
                    errors.append(
                        f'符号反查阻断（规则{rule}日期与剂量张冠李戴）：描述写“{cited_date}”剂量为“{cited_dose}”，但源记录该日实际剂量为“{actual_str}”'
                    )

    # 4. Rule 17: SAE未标记 vs AE未记录 misuse veto
    if rule == '17':
        ckey = finding.get('catalog_key', '')
        if (ckey == '17_sae_unmarked_in_ae' or desc.startswith('SAE未标记')) and not facts.get('ae_same_event'):
            errors.append(
                '符号反查阻断（规则17）：通用不良事件一览表无对应事件记录时，必须使用“AE未记录”（catalog_key=17_ae_not_recorded），严禁使用“SAE未标记”'
            )

    # 5. Rule 19 & 20: Lab-only AE cited against parent diary/contact card & Rule 19 out-of-window Day 15-30 rewrite veto
    if rule in ('19', '20'):
        if rule == '19' and re.search(r'第1[5-9]天|第[23]\d天|15[—\-–]30天', desc):
            errors.append(
                '符号反查阻断（规则19）：日记卡仅核对接种后0—14天窗口，严禁引用第15天及以后（15—30天阶段）的跨阶段记录解释日记卡，请直接使用标准草稿'
            )
        quoted_terms = re.findall(r'“([^”]{2,30})”', desc)
        ignore_phrases = {
            '是', '否', '发生不良事件', '未发生不良事件',
            '使用合并用药', '未使用合并用药', '接种其他疫苗', '未接种其他疫苗',
        }
        event_terms = [t for t in quoted_terms if t not in ignore_phrases and not re.search(r'剂|天|采血|随访', t)]
        if event_terms and all(is_lab_abnormality_ae(t) for t in event_terms):
            errors.append(
                f'符号反查阻断（规则{rule}）：所引用的{event_terms}均为实验室检验指标异常，家长不可能在日记卡/联系卡中观察填报'
            )

    return errors


def build_challenge_pack(run, decisions_by_id, out_dir):
    """Generate challenge_pack.md and audit_state.json for Doubao's 4th Red-Team Critic Subagent."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rows_by_id = {r['rid']: r for r in run['records']}
    tasks_by_id = {t['task_id']: t for t in run['tasks']}
    subjects = run.get('subjects') or {}

    challenge_items = []
    type_a_items = []

    for tid, dec in sorted(decisions_by_id.items()):
        if dec.get('status') != '保留':
            continue
        t = tasks_by_id[tid]
        rule = t['rule']
        subj = t['subject']
        draft_descs = {d.get('draft_description', '').strip() for d in (t.get('facts', {}).get('draft_findings') or [])}
        for idx, fnd in enumerate(dec.get('findings') or []):
            desc = (fnd.get('description') or '').strip()
            is_type_b = rule in TYPE_B_RULES or (draft_descs and desc not in draft_descs)
            raw_rows = []
            for rid in (fnd.get('evidence') or t.get('focus') or []):
                rec = rows_by_id.get(rid)
                if not rec:
                    continue
                non_empty = {
                    k: v for k, v in rec['fields'].items()
                    if str(v).strip() and k not in ('id', '序号', '登记号')
                }
                raw_rows.append({'rid': rid, 'role': rec['role'], 'fields': non_empty})

            entry = {
                'challenge_id': f'CH-{len(challenge_items) + len(type_a_items) + 1:03d}',
                'task_id': tid,
                'rule': rule,
                'rule_title': t['title'],
                'subject': subj,
                'site': (subjects.get(subj) or {}).get('site', ''),
                'issue_key': fnd['issue_key'],
                'catalog_key': fnd.get('catalog_key', ''),
                'severity': fnd.get('severity', ''),
                'description': desc,
                'reason': dec.get('reason', ''),
                'raw_focus_records': raw_rows,
            }
            if is_type_b:
                challenge_items.append(entry)
            else:
                type_a_items.append(entry)

    md = [
        '# 写表前红队质检挑刺包（Red-Team Critic Challenge Pack）',
        '',
        f'- **Run ID**: `{run["run_id"]}`',
        f'- **待红队质检的医学/药学问题（Type-B）**: **{len(challenge_items)}** 条',
        f'- **已通过确定性草稿校验的机械问题（Type-A）**: **{len(type_a_items)}** 条',
        '',
        '## 给豆包【红队质检子智能体（Critic Subagent）】的指令',
        '',
        '你是独立于初审员的**临床监查红队质检专家**。下方每条拟提问题均已由脚本自动逆向拼接了**原始 Excel 行的全部非空字段**与**该受试者纵向医学画像**。',
        '请逐条严格回答以下 **3 个反方挑刺问题**：',
        '1. **源表隐藏字段核查**：原始 Excel 行中是否已有 `发生频率（次/天）`、`最高体温（℃）`、`最大直径（mm）`、`其他给药途径`（如“微量泵入”）、`备注` 或 `详细描述` 直接解释了该疑点，而被初审员漏看？',
        '2. **受试者全局上下文核查**：结合该受试者同日伴发的其他 AE（如复合诊断伴随 3 级呕吐、流涕伴随咳嗽）或已关联的对症/抗感染用药，初审员的质疑是否违背事实或割裂了上下文？',
        '3. **儿科临床常识核查**：是否把儿科临床常规写法（如 10% 氯化钾注射液稀释口服、按有效成分质量开具的合理剂量如布洛芬混悬液 0.08g / 氯化钾口服溶液 1g、雾化吸入混悬液用 mg/ml/支、维生素 AD 长期持续补充、单字剂型笔误如“干混悬液”、纯血检异常未记入家长日记卡）误报成了问题？',
        '',
        '### 输出格式（保存为 `audit_review.json`）',
        '```json',
        '{',
        f'  "run_id": "{run["run_id"]}",',
        '  "reviews": [',
        '    {"task_id": "<task_id>", "issue_key": "<issue_key>", "verdict": "approve", "reason": "核对原表全字段与时间轴确认问题真实成立"},',
        '    {"task_id": "<task_id>", "issue_key": "<issue_key>", "verdict": "reject", "reason": "原表发生频率=8次/天已满足3级标准，属初审漏读误报，予以剔除"},',
        '    {"task_id": "<task_id>", "issue_key": "<issue_key>", "verdict": "revise", "reason": "修正日期配对", "revised_description": "<修正后的规范描述>"}',
        '  ]',
        '}',
        '```',
        '',
        '---',
        '',
        '## 待逐条挑刺的 Type-B 医学/药学问题清单',
        '',
    ]

    for item in challenge_items:
        subj = item['subject']
        prof = build_subject_timeline_summary(subj, subjects.get(subj, {}), rows_by_id, active_rules={item['rule']})
        md.extend([
            f'### [{item["challenge_id"]}] `{item["task_id"]}` | 受试者 `{subj}`（{item["site"]}）| 规则 {item["rule"]}（{item["rule_title"]}）',
            f'- **`issue_key`**: `{item["issue_key"]}` | **`catalog_key`**: `{item["catalog_key"]}` | **程度**: `{item["severity"]}`',
            f'- **初审拟提描述**: > **{item["description"]}**',
            f'- **初审判定理由**: {item["reason"]}',
            '- **【脚本逆向调取的原始 Excel 行全量非空字段】**:',
        ])
        for rr in item['raw_focus_records']:
            md.append(f'  - `[{rr["role"]}]` `{json.dumps(rr["fields"], ensure_ascii=False)}`')
        md.append('- **【该受试者纵向上下文】**:')
        md.append(format_subject_timeline_md(prof))
        md.append('')
        md.append('---')
        md.append('')

    pack_path = out_dir / 'challenge_pack.md'
    pack_path.write_text('\n'.join(md) + '\n', encoding='utf-8')

    audit_state = {
        'run_id': run['run_id'],
        'type_b_challenge_count': len(challenge_items),
        'type_a_auto_verified_count': len(type_a_items),
        'challenges': challenge_items,
        'audit_token': digest([run['run_id'], [c['issue_key'] for c in challenge_items]]),
    }
    state_path = out_dir / 'audit_state.json'
    write_json(state_path, audit_state)
    return {'challenge_pack': str(pack_path), 'audit_state': str(state_path), 'audit_token': audit_state['audit_token'], 'type_b_count': len(challenge_items), 'type_a_count': len(type_a_items)}


def apply_audit_review(decisions_by_id, audit_review_path):
    """Apply Red-Team Critic Subagent verdicts (approve / reject / revise) to decisions_by_id before finalize."""
    review_data = json.loads(Path(audit_review_path).read_text(encoding='utf-8'))
    reviews = review_data.get('reviews') if isinstance(review_data, dict) else review_data
    if not isinstance(reviews, list):
        raise ValueError('audit_review must contain a list of reviews')

    stats = {'approved': 0, 'rejected': 0, 'revised': 0}
    by_task_issue = {}
    for item in reviews:
        tid = (item.get('task_id') or '').strip()
        ikey = (item.get('issue_key') or '').strip()
        verdict = (item.get('verdict') or 'approve').strip().lower()
        if verdict not in ('approve', 'reject', 'revise'):
            raise ValueError(f'Invalid audit_review verdict for {tid}/{ikey}: {verdict}')
        by_task_issue[(tid, ikey)] = item

    for tid, dec in list(decisions_by_id.items()):
        if dec.get('status') != '保留':
            continue
        kept_findings = []
        rejected_reasons = []
        for fnd in dec.get('findings') or []:
            ikey = fnd.get('issue_key', '')
            rev = by_task_issue.get((tid, ikey)) or by_task_issue.get((tid, ''))
            if not rev:
                kept_findings.append(fnd)
                continue
            verdict = rev['verdict'].strip().lower()
            if verdict == 'reject':
                stats['rejected'] += 1
                rejected_reasons.append(rev.get('reason') or '经红队质检判定为假阳性予以剔除')
            elif verdict == 'revise':
                stats['revised'] += 1
                new_desc = (rev.get('revised_description') or '').strip()
                if not new_desc:
                    raise ValueError(f'audit_review verdict=revise requires revised_description for {tid}/{ikey}')
                fnd = {**fnd, 'description': new_desc}
                if rev.get('revised_severity'):
                    fnd['severity'] = rev['revised_severity']
                if rev.get('override_reason'):
                    fnd['override_reason'] = rev['override_reason']
                kept_findings.append(fnd)
            else:
                stats['approved'] += 1
                kept_findings.append(fnd)
        if kept_findings:
            dec['findings'] = kept_findings
        elif rejected_reasons:
            dec['status'] = '排除'
            dec['findings'] = []
            dec['reason'] = f'[红队质检剔除] {"；".join(rejected_reasons)}'
    return stats
