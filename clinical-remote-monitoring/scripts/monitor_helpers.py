"""v3.0 Unified Helper Facade: Re-exports clinical_tagger, rules_ae, rules_med, rules_cross, and compact batch generators."""
from collections import defaultdict
import json
from pathlib import Path
import re

from clinical_tagger import (
    classify_dosage_form,
    evaluate_ae_grade_support,
    evaluate_liquid_mass_unit,
    evaluate_route_compatibility,
    get_solicited_symptoms,
    is_lab_abnormality_ae,
    is_routine_supplement,
    load_clinical_kb,
    parse_grade_number,
)
from rules_ae import build_rule02_drafts, can_l0_exclude_rule04
from rules_cross import build_card_drafts, build_fu_drafts
from rules_med import (
    UNIT_ALIASES,
    build_med_dataset_modes,
    norm_drug_name,
    normalize_unit,
    parse_dose,
    rule09_risk_signals,
)

SOLICITED_SYMPTOMS = get_solicited_symptoms()


def load_catalog():
    path = Path(__file__).resolve().parent.parent / 'references' / 'finding-catalog.json'
    if not path.exists():
        return {'banned_vague_labels': [], 'entries': {}}
    return json.loads(path.read_text(encoding='utf-8'))


def _rule15_has_unmatched_mention(facts):
    mentioned = facts.get('mentioned') or []
    related = facts.get('related') or {}
    if 'ae' in mentioned and not related.get('ae_matches'):
        return True
    if 'sae' in mentioned and not related.get('sae_matches'):
        return True
    if 'medication' in mentioned and not related.get('medication_matches'):
        return True
    if 'vaccine' in mentioned:
        vacs = related.get('vaccines') or []
        if not any(v.get('within_30d_of_event') for v in vacs):
            return True
    return False


def assign_task_tier(task):
    """Classify every non-L0 task into L1 (high-risk / deterministic anomaly) or L2 (compact semantic scan)."""
    rule, facts = task['rule'], task['facts']
    if task.get('identity_conflict'):
        return 'L1'
    if rule == '01':
        pr = facts.get('pathogen_review') or {}
        return 'L1' if facts.get('missing') or pr.get('pathogen_or_test_only') else 'L2'
    if rule in ('02', '08', '18', '19', '20'):
        return 'L1'
    if rule == '03':
        if facts.get('before_first_vaccination') or facts.get('status') != 'calculated' or not facts.get('dose_matches') or not facts.get('phase_matches'):
            return 'L1'
        return 'L2'
    if rule == '04':
        if facts.get('severity_in_term'):
            return 'L1'
        gnum = parse_grade_number(facts.get('recorded'))
        allowed = facts.get('allowed_grades')
        if allowed and gnum and gnum not in allowed:
            return 'L1'
        tc = facts.get('temperature_grade_candidates')
        if tc and gnum and gnum not in tc:
            return 'L1'
        dg = facts.get('diameter_only_grade')
        if dg and gnum and dg != gnum:
            return 'L1'
        fg = facts.get('frequency_component_grade')
        if fg and gnum and fg != gnum:
            return 'L1'
        if gnum == 4:
            return 'L1'
        if gnum == 3:
            if facts.get('numeric_supports_grade') or facts.get('is_hospitalized') or facts.get('concurrent_same_or_higher_grade_aes'):
                return 'L2'
            return 'L1'
        return 'L2'
    if rule == '05':
        if facts.get('r5a_in_scope') and not facts.get('infection_or_pathogen_label') and not facts.get('potential_alternative_medications'):
            return 'L1'
        return 'L2'
    if rule in ('06', '07', '12'):
        return 'L2'
    if rule == '09':
        if facts.get('missing') or facts.get('risk_flags'):
            return 'L1'
        return 'L2'
    if rule == '10':
        return 'L1' if facts.get('time_result') != 'pass' else 'L2'
    if rule == '11':
        treatment = re.sub(r'^\d+[.、]\s*', '', str(facts.get('treatment', '')).strip())
        untreated_with_med = treatment in ('未治疗', '无', '未采取措施') and bool(facts.get('matched_medications'))
        return 'L1' if facts.get('treatment_without_medication_forced_review') or untreated_with_med else 'L2'
    if rule == '13':
        return 'L1' if facts.get('flags') or facts.get('absolute_answer_hit') else 'L2'
    if rule == '14':
        # Only escalate Rule 14 to L1 when V1 fever clause is misapplied to later doses or medical reason lacks exclusion item
        if facts.get('v1_fever_on_later_dose') or (not facts.get('is_non_medical_or_deferred') and not facts.get('exclusion_items')):
            return 'L1'
        return 'L2'
    if rule == '15':
        return 'L1' if facts.get('flags') or _rule15_has_unmatched_mention(facts) else 'L2'
    if rule == '16':
        return 'L1' if facts.get('route_mismatches') or facts.get('dose_outliers') else 'L2'
    if rule == '17':
        return 'L1'
    return 'L2'


def _compact_cell(val, max_len=60):
    s = re.sub(r'[\r\n\t|]+', ' ', str(val or '')).strip()
    return (s[:max_len - 1] + '…') if len(s) > max_len else s


def compact_row_for_task(task, rows_by_id):
    """Build a 1-line compact summary dict for ultra-low-token batch scanning."""
    rule, facts = task['rule'], task['facts']
    subj = task['subject']
    tid = task['task_id']
    r0 = rows_by_id.get(task['focus'][0]) if task.get('focus') else None
    f0 = r0['fields'] if r0 else {}

    if rule == '09':
        route = facts.get('route', '')
        rd = facts.get('route_detail', '')
        route_s = f'{route}({rd})' if rd else route
        return {
            'task_id': tid, 'subject': subj,
            'age_m': facts.get('age_at_start_months', ''),
            'name': facts.get('name', ''),
            'dose': facts.get('dose', ''),
            'freq': facts.get('frequency', ''),
            'route': route_s,
            'indication': facts.get('indication', ''),
            'dates': f'{facts.get("start", "")}~{facts.get("end", "")}',
            'same_drug_history': _compact_cell(facts.get('same_drug_history', ''), 65),
            'flags': ','.join(facts.get('risk_flags') or facts.get('missing') or []),
            'note': _compact_cell(facts.get('explanation', ''), 40),
        }
    if rule == '10':
        med = facts.get('medication') or {}
        aes = ';'.join(f'{a.get("name", "")}({a.get("start", "")}~{a.get("end", "")})' for a in (facts.get('linked_ae') or [])[:3])
        return {
            'task_id': tid, 'subject': subj,
            'time_result': facts.get('time_result', ''),
            'med': f'{med.get("name", "")}({med.get("start", "")}~{med.get("end", "")})',
            'routine_supp': bool(facts.get('is_routine_supplement')),
            'indication': med.get('indication', ''),
            'linked_ae': _compact_cell(aes, 70),
            'note': _compact_cell(facts.get('explanation', ''), 40),
        }
    if rule == '04':
        return {
            'task_id': tid, 'subject': subj,
            'event': facts.get('event', ''),
            'grade': facts.get('recorded', ''),
            'temp': facts.get('temperature', ''),
            'diam_cm': facts.get('diameter_cm', ''),
            'freq': facts.get('recorded_frequency_per_day', ''),
            'treatment': f0.get('治疗情况', ''),
            'support': _compact_cell(facts.get('grade_evidence_summary', ''), 55),
            'detail': _compact_cell((f0.get('详细描述', '') or '') + ' ' + (f0.get('备注', '') or ''), 65),
        }
    if rule == '05':
        tx_meds = '、'.join(m.get('name', '') for m in (facts.get('linked_treatment_medications') or [])[:3])
        co_aes = '、'.join(a.get('name', '') for a in (facts.get('concurrent_other_aes') or [])[:3])
        return {
            'task_id': tid, 'subject': subj,
            'event': facts.get('event', ''),
            'grade': facts.get('grade', ''),
            'causality': facts.get('recorded_causality', ''),
            'days': facts.get('days_since_last_vaccination', ''),
            'solicited_or_local': bool(facts.get('is_solicited_or_listed')),
            'infection': bool(facts.get('infection_or_pathogen_label')),
            'prior_cause_meds': len(facts.get('potential_alternative_medications') or []),
            'linked_tx_meds': _compact_cell(tx_meds, 45),
            'concurrent_aes': _compact_cell(co_aes, 45),
            'detail': _compact_cell(facts.get('ae_rationale_text', ''), 50),
        }
    if rule == '01':
        return {
            'task_id': tid, 'subject': subj,
            'event': facts.get('event', ''),
            'missing': ','.join(facts.get('missing') or []),
            'pathogen_only': bool((facts.get('pathogen_review') or {}).get('pathogen_or_test_only')),
            'detail': _compact_cell(facts.get('explanation', ''), 70),
        }
    if rule in ('06', '12'):
        items = []
        for rid in task['focus'][:8]:
            rec = rows_by_id.get(rid)
            if not rec:
                continue
            rf = rec['fields']
            nm = rf.get('药物通用名称') if rule == '12' else (rf.get('征集性症状/体征') or rf.get('非征集性不良事件/SAE/AESI名称') or '')
            items.append(f'{nm}({rf.get("开始日期", "")}~{rf.get("结束日期", "")})')
        return {
            'task_id': tid, 'subject': subj, 'count': len(task['focus']),
            'records': _compact_cell(' ; '.join(items), 120),
        }
    if rule in ('19', '20', '18', '02'):
        drafts = facts.get('draft_findings') or []
        return {
            'task_id': tid, 'subject': subj,
            'draft_count': len(drafts),
            'drafts': _compact_cell(' || '.join(d.get('draft_description', '') for d in drafts), 140),
        }
    return {
        'task_id': tid, 'subject': subj,
        'focus_count': len(task.get('focus') or []),
        'summary': _compact_cell(
            json.dumps({k: v for k, v in facts.items() if k not in ('vaccinations', 'same_drug_records', 'window_records')}, ensure_ascii=False),
            120,
        ),
    }


def write_compact_batches(out_dir, run_id, tasks, rows_by_id, batch_size=50):
    """Write rule-grouped L1/L2 compact batches (both JSON and scannable Markdown tables) and return registry."""
    batches_dir = out_dir / 'batches'
    batches_dir.mkdir(exist_ok=True)
    grouped = defaultdict(list)
    for t in tasks:
        grouped[(t['tier'], t['rule'])].append(t)

    registry = {}
    index_rows = []
    for (tier, rule) in sorted(grouped.keys()):
        group_tasks = grouped[(tier, rule)]
        for idx in range(0, len(group_tasks), batch_size):
            chunk = group_tasks[idx:idx + batch_size]
            part = idx // batch_size + 1
            batch_id = f'{tier}_rule_{rule}_batch_{part:02d}'
            task_ids = [t['task_id'] for t in chunk]
            registry[batch_id] = {
                'batch_id': batch_id,
                'tier': tier,
                'rule': rule,
                'count': len(chunk),
                'allow_batch_exclude': tier == 'L2',
                'task_ids': task_ids,
            }
            compact_rows = [compact_row_for_task(t, rows_by_id) for t in chunk]
            payload = {
                'run_id': run_id,
                'batch_id': batch_id,
                'tier': tier,
                'rule': rule,
                'allow_batch_exclude': tier == 'L2',
                'tasks': [
                    {
                        'task_id': t['task_id'],
                        'subject': t['subject'],
                        'focus': t['focus'],
                        'identity_conflict': t['identity_conflict'],
                        'compact': crow,
                        'facts': t['facts'],
                    }
                    for t, crow in zip(chunk, compact_rows)
                ],
            }
            (batches_dir / f'{batch_id}.json').write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8'
            )
            headers = list(compact_rows[0].keys()) if compact_rows else ['task_id', 'subject']
            md_lines = [
                f'# {batch_id} ({tier} | 规则 {rule} | 共 {len(chunk)} 条 | {"可批量排除其余正常项" if tier == "L2" else "L1高风险：须逐条独立复核"})',
                '',
                '| ' + ' | '.join(headers) + ' |',
                '|' + '|'.join(['---'] * len(headers)) + '|',
            ]
            for crow in compact_rows:
                md_lines.append('| ' + ' | '.join(_compact_cell(crow.get(h, ''), 140) for h in headers) + ' |')
            (batches_dir / f'{batch_id}.md').write_text('\n'.join(md_lines) + '\n', encoding='utf-8')
            index_rows.append({
                'batch_id': batch_id, 'tier': tier, 'rule': rule,
                'count': len(chunk), 'allow_batch_exclude': tier == 'L2',
                'md_file': f'batches/{batch_id}.md', 'json_file': f'batches/{batch_id}.json',
            })
    (batches_dir / 'index.json').write_text(
        json.dumps({'run_id': run_id, 'batches': index_rows}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8'
    )
    return registry
