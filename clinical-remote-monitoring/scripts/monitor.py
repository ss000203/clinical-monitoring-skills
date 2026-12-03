"""v3.0 Modular Clinical Remote Monitoring Engine (with Doubao Multi-Subagent Workbooks, Subject Timelines, Symbolic Fact Veto, and Pre-Delivery Red-Team Critic Audit)."""
import argparse
from collections import Counter, defaultdict
import datetime as dt
import hashlib
import json
from pathlib import Path
import re

import check_descriptions
from ingest import (
    CROSS_ROLES,
    NS,
    REL,
    RULES,
    SCHEMAS,
    SYM_CLASSES,
    day,
    digest,
    dump,
    event_name,
    label,
    load_data,
    number,
    resolve_subject_site,
    sym_class,
    trusted_fields,
    write_json,
    xlsx_sheets,
)
from monitor_helpers import (
    SOLICITED_SYMPTOMS,
    _rule15_has_unmatched_mention,
    assign_task_tier,
    build_card_drafts,
    build_fu_drafts,
    build_med_dataset_modes,
    build_rule02_drafts,
    can_l0_exclude_rule04,
    load_catalog,
    norm_drug_name,
    parse_grade_number,
    rule09_risk_signals,
    write_compact_batches,
)
from rules_ae import build_rule05_facts, dose_facts, grade_facts, pathogen_facts
from rules_cross import (
    CARD_CATEGORIES,
    age_years,
    card_event_summary,
    card_mismatches,
    icf_facts,
    record_phase,
    text_identity,
)
from rules_med import cvac_facts, links_for, medication_time
from timeline import write_subagent_workbooks
from verifier import apply_audit_review, build_challenge_pack, symbolic_fact_veto

VERSION = '3.0.0'


def vaccination_window(start, vaccines):
    """Locate the latest completed vaccination before an event; 0 and 30 are included."""
    if not start:
        return {'status': 'unknown', 'reason': 'event_start_unavailable', 'in_30d': None}
    if not vaccines:
        return {'status': 'unknown', 'reason': 'vaccination_records_unavailable', 'in_30d': None}
    completed = [r for r in vaccines if label(r['fields'].get('是否完成接种', '')) == '是']
    if not completed:
        return {'status': 'unknown', 'reason': 'completed_vaccination_unavailable', 'in_30d': None}
    times = []
    for r in completed:
        date = day(r['fields'].get('接种时间', ''))
        if not date:
            return {'status': 'unknown', 'reason': 'vaccination_date_unavailable', 'in_30d': None}
        times.append({'date': date, 'dose': number(r['fields'].get('剂次')), 'rid': r['rid']})
    previous = [t for t in times if t['date'] <= start]
    if not previous:
        return {'status': 'outside_30d', 'reason': 'before_first_vaccination', 'in_30d': False}
    last = max(previous, key=lambda t: t['date'])
    days = (start - last['date']).days
    return {
        'status': 'within_30d' if days <= 30 else 'outside_30d',
        'reason': '' if days <= 30 else 'more_than_30_days_after_latest_vaccination',
        'in_30d': days <= 30,
        'days_since_last_vaccination': days,
        'last_vaccination_date': last['date'].isoformat(),
        'last_vaccination_dose': last['dose'],
        'last_vaccination_rid': last['rid'],
        'window_includes_day_0_and_day_30': True,
    }


def phase_of_window(window):
    days = window.get('days_since_last_vaccination')
    if days is None or days < 0:
        return ''
    return '0-14天' if days <= 14 else '15-30天' if days <= 30 else '30天外'


def dates_relation(a_start, a_end, b_start, b_end):
    if not a_start or not b_start:
        return 'unknown'
    if a_start == b_start:
        return 'same'
    if a_start <= (b_end or b_start) and b_start <= (a_end or a_start):
        return 'overlap'
    return 'different'


def common_substring_len(a, b):
    best = 0
    for i in range(len(a)):
        for j in range(i + best + 1, len(a) + 1):
            if a[i:j] in b:
                best = j - i
            else:
                break
    return best


def diagnosis_match(ae_name, ae_text, diagnosis):
    """exact = same event named consistently; partial = likely same event, needs semantic review."""
    if not diagnosis:
        return ''
    norm = lambda s: re.sub(r'[（(][^）)]*[）)]|[\s，,、;；]', '', s or '')
    for candidate in {ae_name, ae_text}:
        if not candidate:
            continue
        if diagnosis in candidate or (ae_name and ae_name in diagnosis):
            return 'exact'
        if norm(diagnosis) and norm(diagnosis) in norm(candidate):
            return 'exact'
    if ae_name and common_substring_len(norm(diagnosis), norm(ae_name)) >= 4:
        return 'partial'
    if ae_text and common_substring_len(norm(diagnosis), norm(ae_text)) >= 6:
        return 'partial'
    return ''


def build_cross(records, limits, subjects, tasks, catalog=None):
    """Rules 13-20. Deterministic pre-checks, lab-only AE filtering, dual-side dose anchoring, and untouched Rule 18."""
    catalog = catalog or load_catalog()
    groups = defaultdict(lambda: defaultdict(list))
    for r in records:
        if r['role'] not in CROSS_ROLES and r['role'] not in ('ae', 'med', 'vac', 'enrol', 'sae_context'):
            continue
        key = r['subject']
        if not key and r['role'] in CROSS_ROLES:
            screen = r['fields'].get('筛选号', '')
            if screen:
                key = '筛选:' + screen
        if not key:
            continue
        groups[key][r['role']].append(r)

    unit_counts, value_counts = defaultdict(Counter), defaultdict(Counter)
    for r in records:
        if r['role'] != 'cvac':
            continue
        f = r['fields']
        m = re.match(r'^\s*([\d.]+)\s*(.*)$', f.get('接种剂量', ''))
        if m:
            unit_counts[f.get('疫苗名称', '')][m[2].strip()] += 1
            value_counts[(f.get('疫苗名称', ''), m[2].strip())][float(m[1])] += 1
    unit_mode = {k: v.most_common(1)[0][0] for k, v in unit_counts.items() if v}
    value_mode = {k: v.most_common(1)[0][0] for k, v in value_counts.items() if v}

    ae_index = {}
    for key, g in groups.items():
        rows = []
        for a in g['ae']:
            f = a['fields']
            text = ' '.join([f.get('症状类型', ''), f.get('征集性症状/体征', ''), f.get('非征集性不良事件/SAE/AESI名称', ''), f.get('详细描述', '')])
            rows.append({
                'rid': a['rid'], 'start': day(f.get('开始日期', '')), 'end': day(f.get('结束日期', '')),
                'dose': number(f.get('发生剂次')), 'class': sym_class(text), 'name': event_name(a),
                'sae': label(f.get('是否为严重不良事件（SAE）', '')), 'text': text,
            })
        ae_index[key] = rows

    sae_clusters = {}
    for key, g in groups.items():
        clusters = {}
        for s in g['sae_context']:
            f = s['fields']
            cid = f.get('sameId') or 'rid:' + s['rid']
            cluster = clusters.setdefault(cid, {'id': cid, 'reports': []})
            cluster['reports'].append(s)
        result = []
        for cluster in clusters.values():
            reports = cluster['reports']
            def report_rank(s):
                f = s['fields']
                return (day(f.get('报告时间', '')) or dt.date.min, f.get('录入日期', ''))
            current = next(
                (s for s in sorted(reports, key=report_rank, reverse=True) if '总结' in s['fields'].get('报告类型', '')),
                None,
            ) or max(reports, key=report_rank)
            diagnoses = list(dict.fromkeys(
                s['fields'].get('SAE的医学术语（诊断）', '') for s in reports
                if s['fields'].get('SAE的医学术语（诊断）', '')
            ))
            result.append({
                **cluster, 'current': current, 'diagnoses': diagnoses,
                'current_diagnosis': current['fields'].get('SAE的医学术语（诊断）', ''),
            })
        sae_clusters[key] = result

    for key in sorted(groups):
        g = groups[key]
        if key not in subjects:
            site, conflict = resolve_subject_site(key, g, limits)
            subjects[key] = {
                'site': site, 'identity_conflict': conflict,
                'records': {role: [r['rid'] for r in rr] for role, rr in sorted(g.items())},
            }
        else:
            for role, rr in g.items():
                subjects[key]['records'].setdefault(role, [r['rid'] for r in rr])
        conflict = subjects[key].get('identity_conflict', False)
        aes = ae_index.get(key, [])
        births = {day(r['fields'].get('出生日期', '')) for r in g['enrol'] if day(r['fields'].get('出生日期', ''))}
        birth = next(iter(births)) if len(births) == 1 else None

        def task(rule, focus, facts, suffix=''):
            tid = rule + '-' + digest([key, suffix, sorted(focus)])[:16]
            tasks.append({
                'task_id': tid, 'rule': rule, 'title': RULES[rule], 'subject': key,
                'focus': focus, 'context_subject': key, 'facts': facts, 'identity_conflict': conflict,
            })

        for r in g['icf']:
            task('13', [r['rid']], icf_facts(r))
        for r in g['rxpd']:
            f = r['fields']
            can = f.get('是否可以入选', '') or f.get('是否可以接种', '')
            stage = 'V1' if 'V1' in (f.get('事项', '') + f.get('阶段', '')) or f.get('是否可以入选') else '后续剂次'
            reason = f.get('不可入选原因', '') or f.get('不可接种原因', '')
            other_reason = f.get('其他不可入选原因说明', '') or f.get('其他不可接种原因说明', '')
            exclusion_items = f.get('符合的排除标准项', '')
            note = f.get('备注', '')
            combined_reason = f'{reason} {other_reason} {note}'
            is_non_medical = bool(re.search(
                r'家长拒绝|受试者拒绝|主动退出|不同意|不愿|放弃|失访|未到场|推迟|暂缓|家长不同意|家属不同意',
                combined_reason,
            ))
            v1_fever_on_later = stage != 'V1' and '37.3' in (exclusion_items or '')
            task('14', [r['rid']], {
                'stage': stage, 'can_enrol': can,
                'reason': reason,
                'other_reason': other_reason,
                'exclusion_items': exclusion_items, 'note': note,
                'is_non_medical_or_deferred': is_non_medical,
                'v1_fever_on_later_dose': v1_fever_on_later,
                'v1_fever_clause_not_for_later_doses': True, 'source_file': r['source']['file'],
            })
        for role, kind in (('note', '备注说明'), ('deviation', '偏离事件描述'), ('violation', '违背事件描述')):
            for r in g[role]:
                facts = text_identity(r, kind, birth)
                desc = facts['description']
                event_date = day(facts['event_date'])
                related = {}
                if 'vaccine' in facts['mentioned']:
                    hits = []
                    for v in g['cvac']:
                        vd = day(v['fields'].get('接种日期', ''))
                        in_window = bool(event_date and vd and 0 <= (vd - event_date).days <= 30) or not event_date
                        hits.append({
                            'rid': v['rid'], 'name': v['fields'].get('疫苗名称', ''),
                            'date': vd.isoformat() if vd else '', 'within_30d_of_event': in_window,
                        })
                    related['vaccines'] = hits
                if 'ae' in facts['mentioned']:
                    klasses = {sym_class(desc)}
                    related['ae_matches'] = [a['rid'] for a in aes if a['class'] in klasses]
                if 'sae' in facts['mentioned']:
                    related['sae_matches'] = [s['rid'] for s in g['sae_context']]
                if 'medication' in facts['mentioned']:
                    related['medication_matches'] = [m['rid'] for m in g['med']]
                facts['related'] = related
                facts.update({
                    'record_type': kind, 'row_sex': r['fields'].get('性别', ''),
                    'row_subject': r['fields'].get('研究号', ''), 'filter_no': r['fields'].get('筛选号', ''),
                    'enrol_sexes': sorted({e['fields'].get('性别', '') for e in g['enrol'] if e['fields'].get('性别')}),
                    'birth_date': birth.isoformat() if birth else '',
                    'reverse_vaccine_to_deviation_check_disabled': True,
                })
                task('15', [r['rid']], facts, suffix=role)
        for r in g['cvac']:
            task('16', [r['rid']], cvac_facts(r, unit_mode, value_mode))
        for a in g['ae']:
            if label(a['fields'].get('是否为严重不良事件（SAE）', '')) != '是':
                continue
            name = event_name(a)
            ae_start = day(a['fields'].get('开始日期', ''))
            ae_end = day(a['fields'].get('结束日期', ''))
            exact, partial, date_mismatches = [], [], []
            for cluster in sae_clusters.get(key, []):
                levels = [diagnosis_match(name, a['fields'].get('详细描述', ''), diagnosis) for diagnosis in cluster['diagnoses']]
                sae_start = day(cluster['current']['fields'].get('SAE发生时间', ''))
                sae_end = day(cluster['current']['fields'].get('SAE结束日期', ''))
                relation = dates_relation(ae_start, ae_end, sae_start, sae_end)
                if 'exact' in levels:
                    if relation in ('same', 'overlap'):
                        exact.append(cluster['current']['rid'])
                    elif relation == 'different':
                        date_mismatches.append(cluster['current']['rid'])
                    else:
                        partial.append(cluster['current']['rid'])
                elif 'partial' in levels and relation != 'different':
                    partial.append(cluster['current']['rid'])
            task('17', [a['rid']], {
                'direction': 'ae_sae_flag_to_sae_table', 'event': name,
                'ae_start': ae_start.isoformat() if ae_start else '',
                'ae_end': ae_end.isoformat() if ae_end else '',
                'ae_severity': a['fields'].get('严重程度', ''),
                'sae_current': [
                    {'rid': c['current']['rid'], 'diagnosis': c['current_diagnosis'], 'report_type': c['current']['fields'].get('报告类型', '')}
                    for c in sae_clusters.get(key, [])
                ],
                'matched_sae': exact, 'possible_sae': partial, 'sae_name_date_mismatch': date_mismatches,
                'same_name_different_date_is_not_same_event': True,
                'matching_scope': 'sameId全部首次/随访/总结报告及事件日期',
                'recommended_catalog_key': '17_sae_not_recorded',
                'recommended_label': 'SAE未记录',
                'issue_key': key + '|17|' + name,
            })
        unreported_sae_ranges = []
        for cluster in sae_clusters.get(key, []):
            name = cluster['current_diagnosis']
            sae_start = day(cluster['current']['fields'].get('SAE发生时间', ''))
            if not sae_start:
                sae_start = next((d for d in (day(s['fields'].get('SAE发生时间', '')) for s in cluster['reports']) if d), None)
            sae_end = day(cluster['current']['fields'].get('SAE结束日期', ''))
            window = vaccination_window(sae_start, g['vac'])
            exact, partial, date_mismatches = [], [], []
            for a in aes:
                levels = [diagnosis_match(a['name'], a['text'], diagnosis) for diagnosis in cluster['diagnoses']]
                relation = dates_relation(a['start'], a['end'], sae_start, sae_end)
                if 'exact' in levels:
                    if relation in ('same', 'overlap'):
                        exact.append(a)
                    elif relation == 'different':
                        date_mismatches.append(a)
                    else:
                        partial.append(a)
                elif 'partial' in levels and relation != 'different':
                    partial.append(a)
            marked = [a for a in exact if a['sae'] == '是']
            if not marked and sae_start:
                unreported_sae_ranges.append((sae_start, sae_end or sae_start, cluster['id'], name))
            other_marked = [
                {'rid': a['rid'], 'name': a['name'], 'start': a['start'].isoformat() if a['start'] else ''}
                for a in aes if a['sae'] == '是' and a not in marked
            ]
            rec_cat = '17_sae_unmarked_in_ae' if (exact and not marked) else '17_ae_not_recorded'
            rec_lbl = 'SAE未标记' if (exact and not marked) else 'AE未记录'
            task('17', [cluster['current']['rid']], {
                'direction': 'sae_table_to_ae', 'diagnosis': name,
                'sameId': cluster['id'], 'all_diagnoses': cluster['diagnoses'],
                'report_rids': [s['rid'] for s in cluster['reports']],
                'report_types': [s['fields'].get('报告类型', '') for s in cluster['reports']],
                'current_report_type': cluster['current']['fields'].get('报告类型', ''),
                'current_report_date': cluster['current']['fields'].get('报告时间', ''),
                'sae_start': sae_start.isoformat() if sae_start else '',
                'sae_end': cluster['current']['fields'].get('SAE结束日期', ''),
                'sae_severity': cluster['current']['fields'].get('严重程度', ''),
                'window': window, 'window_phase': phase_of_window(window),
                'ae_same_event': [a['rid'] for a in exact],
                'ae_marked_sae': [a['rid'] for a in marked],
                'ae_possible_same_event': [a['rid'] for a in partial],
                'ae_name_date_mismatch': [
                    {'rid': a['rid'], 'name': a['name'], 'start': a['start'].isoformat() if a['start'] else ''}
                    for a in date_mismatches
                ],
                'same_name_different_date_is_not_same_event': True,
                'subject_other_sae_marked_ae': other_marked,
                'ae_table_empty': not aes,
                'not_recorded': not marked and not partial and not other_marked,
                'recommended_catalog_key': rec_cat,
                'recommended_label': rec_lbl,
                'merge_by_subject': False,
                'issue_key': key + '|17|' + cluster['id'],
            })
        seen_fae = set()
        fae_groups = []
        local_red_swelling_idx = {}
        for r in g['fae']:
            f = r['fields']
            start = day(f.get('开始日期', ''))
            text = ' '.join([f.get('症状', ''), f.get('其他症状', ''), f.get('详细描述/诊断', '')]).strip()
            uniq = (start, text)
            if uniq in seen_fae:
                continue
            seen_fae.add(uniq)
            klass = sym_class(text)
            dose_val = f.get('剂次', '')
            if klass == '红肿' and start is not None:
                lkey = (start, dose_val)
                if lkey in local_red_swelling_idx:
                    grp = fae_groups[local_red_swelling_idx[lkey]]
                    grp['rids'].append(r['rid'])
                    if text and text not in grp['texts']:
                        grp['texts'].append(text)
                    detail_val = f.get('详细描述/诊断', '')
                    if detail_val and detail_val not in grp['details']:
                        grp['details'].append(detail_val)
                    continue
                local_red_swelling_idx[lkey] = len(fae_groups)
            fae_groups.append({
                'rids': [r['rid']], 'start': start, 'klass': klass,
                'texts': [text] if text else [], 'dose': dose_val,
                'end': f.get('结束日期', ''), 'severity': f.get('严重程度', ''),
                'details': [f.get('详细描述/诊断', '')] if f.get('详细描述/诊断', '') else [],
            })
        for grp in fae_groups:
            start = grp['start']
            klass = grp['klass']
            text = ' / '.join(grp['texts'])
            window = vaccination_window(start, g['vac'])
            matched = []
            if start:
                for a in aes:
                    if not a['start']:
                        continue
                    if a['class'] == klass and -3 <= (start - a['start']).days <= 10:
                        matched.append(a['rid'])
                    elif a['start'] - dt.timedelta(days=3) <= start <= (a['end'] or a['start']) + dt.timedelta(days=3):
                        matched.append(a['rid'])
            covered_sae_cid = ''
            if not matched and start:
                for s_start, s_end, s_cid, _s_name in unreported_sae_ranges:
                    if s_start - dt.timedelta(days=2) <= start <= s_end + dt.timedelta(days=2):
                        covered_sae_cid = s_cid
                        break
            task('17', grp['rids'], {
                'direction': 'followup_ae_to_ae', 'start': start.isoformat() if start else '',
                'symptom_class': klass, 'window': window, 'window_phase': phase_of_window(window),
                'text': text, 'dose': grp['dose'], 'matched_ae': matched,
                'end': grp['end'], 'severity': grp['severity'],
                'detail': ' / '.join(grp['details']), 'hard_missing': not aes,
                'covered_by_sae_cluster': covered_sae_cid,
                'recommended_catalog_key': '17_ae_not_recorded',
                'recommended_label': 'AE未记录',
                'issue_key': key + '|17|' + (text[:12] or (start.isoformat() if start else 'unknown')),
            })
        for r in g['obs_ae']:
            f = r['fields']
            start = day(f.get('开始日期', ''))
            name = f.get('征集性症状/体征', '') or f.get('非征集性不良事件/SAE/AESI名称', '')
            dose = number(f.get('发生剂次'))
            hits = [a['rid'] for a in aes if a['start'] == start and a['dose'] == dose and a['class'] == sym_class(name)]
            task('17', [r['rid']], {
                'direction': 'observation_ae_to_ae', 'event': name,
                'start': start.isoformat() if start else '', 'end': f.get('结束日期', ''),
                'severity': f.get('严重程度', ''), 'detail': f.get('详细描述/诊断', ''),
                'dose': dose, 'matched_ae': hits,
                'recommended_catalog_key': '17_ae_not_recorded',
                'recommended_label': 'AE未记录',
                'issue_key': key + '|17|' + name,
            })
        # Rule 18: Follow-up logic (kept 100% unchanged per user instruction; deduplicate identical exported rows)
        seen_fu = set()
        for r in g['fu']:
            f = r['fields']
            node, mode = f.get('节点', ''), f.get('随访方式', '')
            other_mode = f.get('其他随访方式', '')
            face_node = '面访' in node
            is_face = '面' in mode
            is_phone = '电话' in mode or '电话' in other_mode
            target = f.get('随访对象', '')
            fu_sig = (
                node, mode, other_mode, target,
                f.get('访视日期', '') or f.get('随访日期', ''),
                f.get('通话时间', ''), f.get('随访地点', ''), f.get('备注', ''), f.get('随访人', ''),
            )
            if fu_sig in seen_fu:
                continue
            seen_fu.add(fu_sig)
            infant = any(k in f.get('分组', '') for k in ('2月龄', '3月龄', '6月龄', '18~24月龄'))
            flags = []
            if face_node and not is_face:
                flags.append('face_node_non_face_explained' if f.get('备注') else 'face_node_non_face_no_note')
            if is_phone and '本人' in target and infant:
                flags.append('phone_self_infant')
            if is_face and target.strip() in ('本人', '受试者本人'):
                flags.append('face_only_self')
            if is_face and f.get('通话时间'):
                flags.append('face_with_call_no_site' if not f.get('随访地点') else 'face_with_call')
            if not flags:
                continue
            fu_facts = {
                'node': node, 'mode': mode, 'other_mode': other_mode, 'target': target,
                'call_time': f.get('通话时间', ''), 'visit_site': f.get('随访地点', ''),
                'note': f.get('备注', ''), 'researcher': f.get('随访人', ''), 'flags': flags,
                'group_key': key.split('|')[0] + '|18|' + f.get('随访人', ''),
            }
            fu_facts['draft_findings'] = build_fu_drafts(key, r['rid'], fu_facts, catalog)
            task('18', [r['rid']], fu_facts)

        rule17_ae_cover = {'0-14天': set(), '15-30天': set()}
        rule11_med_cover = {'0-14天': set(), '15-30天': set()}
        ae_by_rid = {r['rid']: r for r in g['ae']}
        for existing in tasks:
            if existing['subject'] != key:
                continue
            facts = existing['facts']
            if existing['rule'] == '17':
                direction = facts.get('direction')
                window = facts.get('window', {})
                phase = facts.get('window_phase', '')
                dose = window.get('last_vaccination_dose')
                if dose is None:
                    dose = number(facts.get('dose'))
                covered = False
                if direction == 'followup_ae_to_ae':
                    covered = not facts.get('matched_ae') and not facts.get('covered_by_sae_cluster')
                elif direction == 'sae_table_to_ae':
                    covered = bool(facts.get('not_recorded'))
                elif direction == 'observation_ae_to_ae':
                    covered = not facts.get('matched_ae')
                    phase = '0-14天'
                if covered and phase in rule17_ae_cover and dose is not None:
                    rule17_ae_cover[phase].add(dose)
            elif existing['rule'] == '11' and facts.get('treatment_without_medication_forced_review') and not facts.get('covered_by_concurrent_diagnosis_ae'):
                for rid in existing['focus']:
                    ae = ae_by_rid.get(rid)
                    if not ae:
                        continue
                    dose = number(ae['fields'].get('发生剂次'))
                    if dose is None:
                        continue
                    ae_phase = ae['fields'].get('发生阶段', '')
                    if ae_phase in rule11_med_cover:
                        rule11_med_cover[ae_phase].add(dose)
                    if '住院' in label(ae['fields'].get('治疗情况', '')) or not facts.get('same_dose_medications'):
                        rule11_med_cover['0-14天'].add(dose)
                        rule11_med_cover['15-30天'].add(dose)

        for card_role, rule, phase, kind in (('diary', '19', '0-14天', 'diary'), ('lxk', '20', '15-30天', 'contact')):
            for r in g[card_role]:
                f = r['fields']
                if card_role == 'lxk' and label(f.get('是否回收联系卡', '')) != '是':
                    continue
                dose = number(f.get('剂次'))
                flags, evidence = card_mismatches(r, g, phase, kind)
                excluded_lab = r.pop('_excluded_lab_only_aes', [])
                suppressed = {}
                if flags.get('ae', '').startswith(kind + '_yes') and dose in rule17_ae_cover[phase]:
                    suppressed['ae'] = flags.pop('ae')
                if flags.get('med', '').startswith(kind + '_yes') and dose in rule11_med_cover[phase]:
                    suppressed['med'] = flags.pop('med')
                issue_keys = {category: key + '|' + rule + '|' + str(dose) + '|' + category for category in flags}
                card_stage_original = f.get('阶段', '')
                drafts = build_card_drafts(key, rule, dose, phase, card_stage_original, flags, evidence, issue_keys, catalog)
                task(rule, [r['rid']], {
                    'dose': dose, 'phase': phase,
                    'card_stage_original': card_stage_original,
                    'stage_name_use_original_without_parenthetical': True,
                    'mismatches': flags, 'suppressed_mismatches': suppressed,
                    'excluded_lab_only_aes': excluded_lab,
                    'window_records': evidence, 'issue_keys': issue_keys,
                    'draft_findings': drafts, 'merge_same_subject_same_dose': False,
                    'other_vaccines_include_all_non_study_vaccines': True,
                    'ae_flag': f.get('是否发生不良事件', ''),
                    'med_flag': f.get('是否使用合并用药', ''),
                    'cvac_flag': f.get('是否接种其他疫苗', ''),
                }, suffix=card_role)


def build(records, limits):
    catalog = load_catalog()
    med_unit_mode, med_value_mode = build_med_dataset_modes(records)
    by_subject = defaultdict(lambda: defaultdict(list))
    by_id = {r['rid']: r for r in records}
    for r in records:
        if not r['subject']:
            if r['role'] in CROSS_ROLES and r['fields'].get('筛选号'):
                continue
            limits.append({'type': 'missing_subject', 'record': r['rid']})
            continue
        by_subject[r['subject']][r['role']].append(r)
    tasks, subjects = [], {}
    for subject in sorted(by_subject):
        group = by_subject[subject]
        if not group['ae'] and not group['med']:
            continue
        site, conflict = resolve_subject_site(subject, group, limits)
        subjects[subject] = {
            'site': site, 'identity_conflict': conflict,
            'records': {role: [r['rid'] for r in rr] for role, rr in sorted(group.items())},
        }
        refs = {m['rid']: links_for(m, group['ae']) for m in group['med']} if not conflict else {}

        def task(rule, focus, facts):
            tid = rule + '-' + digest([subject, sorted(focus)])[:16]
            tasks.append({
                'task_id': tid, 'rule': rule, 'title': RULES[rule], 'subject': subject,
                'focus': focus, 'context_subject': subject, 'facts': facts, 'identity_conflict': conflict,
            })

        for a in group['ae']:
            f = a['fields']
            start, end = day(f.get('开始日期')), day(f.get('结束日期'))
            missing = [k for k in ('开始日期', '严重程度', '治疗情况', '转归', '相关性') if not f.get(k)]
            grading = grade_facts(a, group['ae'])
            name = grading['event']
            if not name:
                missing.append('事件名称或事件类型需核实')
            standard_solicited = (
                label(f.get('不良事件类型', '')) == '征集性不良事件'
                and (grading['listed_event'] or name == '红斑')
            )
            task('01', [a['rid']], {
                'missing': missing, 'event': name,
                'explanation': (f.get('备注', '') or '') + (f.get('详细描述', '') or ''),
                'terminology_review_required': not standard_solicited,
                'pathogen_review': pathogen_facts(name),
                'do_not_infer_event_linkage_from_other_infection_aes': True,
            })
            flags = []
            outcome = label(f.get('转归', ''))
            if outcome in ('痊愈', '症状消失') and not f.get('结束日期'):
                flags.append('recovered_missing_end')
            elif outcome and outcome not in ('痊愈', '症状消失') and f.get('结束日期'):
                flags.append('non_recovered_with_end')
            if start and end and end < start:
                flags.append('end_before_start')
            r02_facts = {'flags': flags, 'duration_days': (end - start).days if start and end else None}
            if flags:
                r02_facts['draft_findings'] = build_rule02_drafts(subject, a, flags, name, catalog)
            task('02', [a['rid']], r02_facts)
            dose = dose_facts(a, [] if conflict else group['vac'])
            task('03', [a['rid']], dose)
            task('04', [a['rid']], grading)
            r05_facts = build_rule05_facts(a, group, dose, refs, diagnosis_match)
            task('05', [a['rid']], r05_facts)

            sae_flag = label(f.get('是否为严重不良事件（SAE）'))
            ended = outcome in ('痊愈', '症状消失')
            sae_missing = []
            sae_open_review = []
            if sae_flag == '是':
                if not f.get('SAE发生日期'):
                    sae_missing.append('SAE发生日期')
                if not f.get('SAE结束日期'):
                    (sae_missing if ended else sae_open_review).append('SAE结束日期')
            task('08', [a['rid']], {
                'non_sae_with_fields': [k for k in ('SAE发生日期', 'SAE结束日期', 'SAE分类') if sae_flag == '否' and f.get(k)],
                'sae_missing_fields': sae_missing,
                'sae_open_end_review': sae_open_review,
                'unfinished_sae_may_have_blank_end': True,
            })
            meds = [mid for mid, links in refs.items() if any(x['record'] == a['rid'] for x in links)]
            treatment = label(f.get('治疗情况', ''))
            forced_treatment_review = not meds and bool(re.search(r'门诊|住院|药物', treatment))
            covered_by_rid = ''
            covered_by_name = ''
            if forced_treatment_review:
                def _ae_dom_key(x):
                    xf = x['fields']
                    xname = event_name(x)
                    return (
                        1 if label(xf.get('是否为严重不良事件（SAE）', '')) == '是' else 0,
                        1 if '住院' in label(xf.get('治疗情况', '')) else 0,
                        parse_grade_number(xf.get('严重程度', '')) or 0,
                        0 if xname in SOLICITED_SYMPTOMS else 1,
                        x['rid'],
                    )
                my_dom = _ae_dom_key(a)
                for other in group['ae']:
                    if other['rid'] == a['rid']:
                        continue
                    of = other['fields']
                    o_meds = [mid for mid, links in refs.items() if any(x['record'] == other['rid'] for x in links)]
                    o_treat = label(of.get('治疗情况', ''))
                    if o_meds or not re.search(r'门诊|住院|药物', o_treat):
                        continue
                    o_start, o_end = day(of.get('开始日期')), day(of.get('结束日期'))
                    rel = dates_relation(start, end, o_start, o_end)
                    same_visit = (rel == 'same') or (rel == 'overlap' and ('住院' in treatment or '住院' in o_treat))
                    if same_visit and _ae_dom_key(other) > my_dom:
                        covered_by_rid = other['rid']
                        covered_by_name = event_name(other)
                        my_dom = _ae_dom_key(other)
            same_dose_medications = []
            for m in group['med']:
                if number(m['fields'].get('剂次')) != number(f.get('发生剂次')):
                    continue
                same_dose_medications.append({
                    'rid': m['rid'], 'name': m['fields'].get('药物通用名称', ''),
                    'start': m['fields'].get('开始日期', ''), 'end': m['fields'].get('结束日期', ''),
                    'indication': m['fields'].get('适应症', ''), 'phase': m['fields'].get('发生阶段', ''),
                    'links': refs.get(m['rid'], []),
                })
            task('11', [a['rid']], {
                'treatment': f.get('治疗情况'), 'matched_medications': meds,
                'subject_has_unresolved_links': any(x['status'] != 'exact' for links in refs.values() for x in links),
                'treatment_without_medication_forced_review': forced_treatment_review,
                'covered_by_concurrent_diagnosis_ae': covered_by_rid,
                'covered_by_concurrent_diagnosis_name': covered_by_name,
                'same_dose_medications': same_dose_medications,
                'exclusion_requires_explicit_non_drug_care_record_error_or_linked_medication': forced_treatment_review,
                'speculative_self_medication_is_not_an_exclusion': True,
            })
        if group['ae']:
            task('06', [a['rid'] for a in group['ae']], {
                'review_all_subject_events': True,
                'same_name_groups': [
                    [a['rid'] for a in group['ae'] if event_name(a) == name]
                    for name in sorted({event_name(a) for a in group['ae']})
                    if name and sum(event_name(a) == name for a in group['ae']) > 1
                ],
            })
        has_actual_history = any(
            label(r['fields'].get('是否有既往病史', '')) == '是'
            or (r['fields'].get('疾病名称', '') or '').strip()
            for r in group['history']
        )
        has_actual_prior_med = any(
            label(r['fields'].get('是否有既往用药史', '')) == '是'
            or (r['fields'].get('药物通用名称', '') or '').strip()
            for r in group['prior_med']
        )
        task('07', [r['rid'] for r in group['history'] + group['prior_med']] or [r['rid'] for r in group['ae'] + group['med']], {
            'requires_project_protocol': True,
            'history_available': has_actual_history,
            'prior_med_available': has_actual_prior_med,
        })
        birth_records = [r for r in group['enrol'] if r['fields'].get('出生日期')]
        birth_dates = {day(r['fields']['出生日期']) for r in birth_records}
        birth = next(iter(birth_dates)) if not conflict and len(birth_dates) == 1 and all(
            trusted_fields(r, ('出生日期',)) for r in birth_records
        ) else None
        for m in group['med']:
            f = m['fields']
            start = day(f.get('开始日期', ''))
            age = (start - birth).days if start and birth and start >= birth and trusted_fields(m, ('开始日期',)) else None
            cur_nname = norm_drug_name(f.get('药物通用名称', ''))
            same_drug = [
                {
                    'rid': other['rid'], 'name': other['fields'].get('药物通用名称', ''),
                    'start': other['fields'].get('开始日期', ''), 'end': other['fields'].get('结束日期', ''),
                    'dose': other['fields'].get('剂量/次', ''), 'frequency': other['fields'].get('频次（次/天）', ''),
                    'route': other['fields'].get('给药途径', ''),
                }
                for other in group['med']
                if cur_nname and norm_drug_name(other['fields'].get('药物通用名称', '')) == cur_nname
            ]
            risk09 = rule09_risk_signals(m, group['med'], med_unit_mode, med_value_mode)
            task('09', [m['rid']], {
                'missing': [k for k in ('药物通用名称', '开始日期', '适应症', '给药途径', '剂量/次', '频次（次/天）') if not f.get(k)],
                'medication_safety_review_required': True,
                'name': f.get('药物通用名称', ''), 'dose': f.get('剂量/次', ''),
                'start': f.get('开始日期', ''), 'end': f.get('结束日期', ''),
                'frequency': f.get('频次（次/天）', ''), 'indication': f.get('适应症', ''),
                'route': f.get('给药途径', ''),
                'route_detail': f.get('其他给药途径', '') or f.get('若“其他”，请说明', ''),
                'explanation': f.get('备注', ''),
                'route_explained': bool(f.get('其他给药途径') or f.get('若“其他”，请说明') or f.get('备注')),
                'age_at_start_days': age,
                'age_at_start_months': round(age / 30.4, 1) if age is not None else None,
                'birth_date': birth.isoformat() if birth else '',
                'same_drug_records': same_drug,
                'age_at_start_sources': [r['rid'] for r in birth_records] if age is not None else [],
                **risk09,
            })
            links = refs.get(m['rid'], [])
            checks = [medication_time(m, by_id[x['record']]) for x in links if x['record']]
            unresolved = conflict or not links or any(x['status'] != 'exact' for x in links)
            state = 'pass' if any(x['status'] == 'pass' for x in checks) else 'unknown' if unresolved or any(x['status'] == 'unknown' for x in checks) else 'fail'
            ae_details = []
            for c in checks:
                ae = by_id.get(c.get('ae'))
                if ae:
                    af = ae['fields']
                    text = ' '.join([af.get('征集性症状/体征', ''), af.get('非征集性不良事件/SAE/AESI名称', '')]).strip()
                    ae_details.append({
                        'rid': ae['rid'], 'name': text, 'start': af.get('开始日期', ''),
                        'end': af.get('结束日期', ''), 'severity': af.get('严重程度', ''),
                        'frequency': af.get('发生频率（次/天）', ''), 'causality': af.get('相关性', ''),
                    })
            task('10', [m['rid']], {
                'links': links, 'time_checks': checks, 'time_result': state,
                'is_routine_supplement': risk09.get('is_routine_supplement', False),
                'medication': {
                    'name': f.get('药物通用名称', ''), 'dose': f.get('剂量/次', ''),
                    'frequency': f.get('频次（次/天）', ''), 'start': f.get('开始日期', ''),
                    'end': f.get('结束日期', ''), 'indication': f.get('适应症', ''),
                    'route': f.get('给药途径', ''),
                },
                'linked_ae': ae_details,
                'explanation': f.get('备注', ''), 'sae_context_is_not_a_confirmed_link': True,
            })
        if group['med']:
            task('12', [m['rid'] for m in group['med']], {'review_all_subject_medications': True})
    build_cross(records, limits, subjects, tasks, catalog=catalog)
    return subjects, tasks


def prepare(args):
    root, out = Path(args.data).resolve(), Path(args.out).resolve()
    if not root.is_dir():
        raise ValueError('data directory missing')
    if out.exists() and any(out.iterdir()):
        raise ValueError('Use an empty output directory; existing runs are preserved')
    out.mkdir(parents=True, exist_ok=True)
    from excel_normalize import has_legacy, normalize_directory, unsupported_excel_files
    norm_manifest = {'version': 1, 'sources': [], 'unsupported': []}
    load_root = root
    if has_legacy(root):
        norm_root = out / '_normalized_input'
        norm_manifest = normalize_directory(root, norm_root)
        load_root = norm_root
    records, inventory, limits = load_data(load_root)
    if load_root != root:
        by_canonical = {src['canonical_file']: src for src in norm_manifest['sources']}
        for item in inventory:
            meta = by_canonical.get(item.get('file'))
            if meta:
                item.update({
                    'original_file': meta['original_file'],
                    'original_format': meta.get('original_format'),
                    'original_sha256': meta.get('original_sha256'),
                    'converter': meta.get('converter'),
                    'fidelity': meta.get('fidelity'),
                })
                if meta.get('formula_values_unverified'):
                    limits.append({
                        'type': 'legacy_xls_formula_values_unverified',
                        'file': item['file'],
                        'original_file': meta['original_file'],
                    })
    for uns in unsupported_excel_files(root):
        limits.append({'type': 'unsupported_excel_format', 'file': uns.relative_to(root).as_posix()})
    write_json(out / 'normalize_manifest.json', norm_manifest)
    subjects, checks = build(records, limits)
    basis = {}
    base_dir = Path(__file__).resolve().parent.parent
    for sub_folder in ('references', 'config'):
        fdir = base_dir / sub_folder
        if fdir.exists():
            for path in sorted(list(fdir.glob('*.md')) + list(fdir.glob('*.json'))):
                basis[f'{sub_folder}/{path.name}' if sub_folder == 'config' else path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    script_dir = Path(__file__).resolve().parent
    helper_sha256 = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(script_dir.glob('*.py'))
        if p.name != Path(__file__).name
    }
    protocol = []
    for name in args.protocol or []:
        path = Path(name)
        protocol.append({'name': path.name, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'text': path.read_text(encoding='utf-8')})
    if not protocol:
        limits.append({'type': 'project_protocol_not_supplied', 'rules': ['04', '05', '07']})
    tasks, script_checks = route_checks(checks, records, limits)
    rows_by_id = {r['rid']: r for r in records}
    batch_registry = write_compact_batches(out, '__pending__', tasks, rows_by_id, batch_size=50)
    payload = {
        'version': VERSION, 'cutoff': args.cutoff, 'source_inventory': inventory,
        'basis': basis, 'script_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        'helper_sha256': helper_sha256, 'protocol': protocol, 'records': records,
        'subjects': subjects, 'tasks': tasks, 'batches': batch_registry,
        'script_checks': script_checks, 'limitations': limits,
    }
    payload['run_id'] = digest(payload)
    write_compact_batches(out, payload['run_id'], tasks, rows_by_id, batch_size=50)
    dispatch_manifest = write_subagent_workbooks(out, payload['run_id'], subjects, tasks, batch_registry, rows_by_id)
    write_json(out / 'run.json', payload)
    write_json(out / 'protocol.json', {'run_id': payload['run_id'], 'protocol': protocol})
    write_json(out / 'limitations.json', {'run_id': payload['run_id'], 'limitations': limits})
    packets = out / 'packets'
    packets.mkdir(exist_ok=True)
    for subject, context in subjects.items():
        selected = {rid for ids in context['records'].values() for rid in ids}
        subj_limits = [x for x in limits if x.get('subject') == subject or x.get('record') in selected]
        packet = {
            'run_id': payload['run_id'], 'subject': subject, 'context': context,
            'records': [r for r in records if r['rid'] in selected],
            'tasks': [t for t in tasks if t['subject'] == subject],
            'subject_limitations': subj_limits,
            'protocol_file': '../protocol.json',
            'limitations_file': '../limitations.json',
        }
        write_json(packets / (digest(subject)[:16] + '.json'), packet)
    write_json(out / 'decisions-template.json', {
        'run_id': payload['run_id'],
        'decisions': [],
        'batch_excludes': [
            {'batch_id': bid, 'reason': '', 'exclude_task_ids': []}
            for bid, bmeta in sorted(batch_registry.items()) if bmeta['allow_batch_exclude']
        ],
    })
    rule_audit = build_rule_audit(tasks, script_checks)
    tiers = {
        'L0_script_excluded': len(script_checks),
        'L1_high_risk': sum(1 for t in tasks if t.get('tier') == 'L1'),
        'L2_compact_semantic': sum(1 for t in tasks if t.get('tier') == 'L2'),
    }
    auto_summary = {
        'auto_decisions_file': dispatch_manifest.get('auto_decisions_file', 'auto_decisions.json'),
        'auto_decided_l1_count': dispatch_manifest.get('auto_decided_l1_count', 0),
        'manual_l1_count': dispatch_manifest.get('manual_l1_count', 0),
        'initial_review_workbook_md': dispatch_manifest.get('initial_review_workbook_md', 'workbooks/initial_review_workbook.md'),
    }
    write_json(out / 'summary.json', {
        'run_id': payload['run_id'], 'version': VERSION,
        'records': dict(Counter(r['role'] for r in records)),
        'tiers': tiers,
        'batches': len(batch_registry),
        'auto_decisions': auto_summary,
        'tasks': dict(Counter(t['rule'] for t in tasks)),
        'script_checks': dict(Counter((t['rule'] + ':' + t['status']) for t in script_checks)),
        'rule_audit': rule_audit,
        'limitations': limits, 'formal_findings': 'not_reviewed',
    })
    print(dump({
        'run_id': payload['run_id'], 'tasks': len(tasks), 'tiers': tiers,
        'auto_decisions': auto_summary,
        'batches': len(batch_registry), 'limitations': len(limits), 'output': str(out),
    }))


def cross_route(rule, facts):
    """Script-level exclusions for rules 13-20; semantic review stays with the model."""
    if rule == '13':
        if not facts['flags'] and not facts['answer_semantic_review_required']:
            return '签署人组合、其他签署人分支及疑问内容均未见规定情形，无疑问答复需复核'
    elif rule == '14':
        if label(facts['can_enrol']) == '是':
            return '本记录判定为可以入选/接种，不属于未入选或未接种原因核查范围'
        if not facts.get('v1_fever_on_later_dose') and (facts.get('is_non_medical_or_deferred') or facts.get('exclusion_items')):
            return '未入选/未接种原因与排除标准项或非医学原因（拒绝/推迟/失访）匹配，且无跨阶段误引用V1发热条款'
    elif rule == '15':
        if not facts['flags'] and not facts['mentioned']:
            return '描述中未提取到归属矛盾，且未提及需跨表核对的AE/SAE/用药/疫苗事件'
        if not facts['flags'] and not _rule15_has_unmatched_mention(facts):
            return '描述中未见身份归属矛盾，且所提及的AE/SAE/用药/疫苗在对应业务表中均有匹配记录'
    elif rule == '16':
        if not facts['route_mismatches'] and not facts['dose_outliers']:
            return '疫苗名称与途径映射一致，剂量单位及量级与同疫苗记录一致'
    elif rule == '17':
        direction = facts['direction']
        window = facts.get('window', {})
        if direction == 'followup_ae_to_ae' and facts.get('covered_by_sae_cluster'):
            return f'同次病程的未入表SAE（{facts["covered_by_sae_cluster"]}）已由SAE核查任务统一覆盖，不按前驱/伴随随访症状重复拆条'
        if direction in ('followup_ae_to_ae', 'sae_table_to_ae') and window.get('status') == 'outside_30d':
            days = window.get('days_since_last_vaccination')
            if days is None:
                return '事件早于首次接种，不属于接种后0—30天通用AE对应核查范围'
            return f'事件距事件前最近一次接种{days}天，超过30天，不要求在通用不良事件一览表补录对应AE'
        if direction in ('followup_ae_to_ae', 'observation_ae_to_ae') and facts['matched_ae']:
            return '在通用AE表中存在同症状类别且时间窗相符的记录'
        if direction == 'ae_sae_flag_to_sae_table' and facts['matched_sae']:
            return 'SAE一览表存在名称及事件日期相符的报告'
        if direction == 'sae_table_to_ae' and facts['ae_marked_sae']:
            return '通用AE表存在名称及事件日期相符的记录且已标记SAE'
    elif rule == '18':
        if facts['flags'] == ['face_node_non_face_explained']:
            return '面访节点改为非面访，备注已说明原因'
    elif rule in ('19', '20'):
        if not facts['mismatches']:
            if facts.get('suppressed_mismatches'):
                return '卡片与对应表的同一根因已由规则17或规则11覆盖，不重复开问题'
            if facts.get('excluded_lab_only_aes'):
                return '卡片填未发生AE，通用AE表同窗口仅有纯实验室检验异常（家长无法在卡片观察填报），确定性豁免'
            return (
                '日记卡三项标志与对应表同剂次0—14天记录一致' if rule == '19'
                else '联系卡三项标志与对应表同剂次15—30天记录一致'
            )
    return None


def route_checks(checks, records, limits):
    rows = {r['rid']: r for r in records}
    duplicate_roles = {x['role'] for x in limits if x['type'] == 'multiple_role_sheets_require_confirmation'}
    vaccines = defaultdict(list)
    role_has_unassigned_records = {r['role'] for r in records if not r['subject']}
    for r in records:
        if r['role'] == 'vac':
            vaccines[r['subject']].append(r)
    vaccination_table_complete = not any(
        x['type'] == 'read_failure' or
        x['type'] in ('missing_table', 'missing_columns', 'multiple_role_sheets_require_confirmation') and x.get('role') == 'vac'
        for x in limits
    ) and all(
        r['subject'] and trusted_fields(r, ('研究号', '是否完成接种', '接种时间', '剂次'))
        for r in records if r['role'] == 'vac'
    )
    history_tables_healthy = not any(
        x['type'] == 'read_failure' or
        (x['type'] in ('missing_table', 'missing_columns', 'multiple_role_sheets_require_confirmation')
         and x.get('role') in ('history', 'prior_med'))
        for x in limits
    )
    review, completed = [], []
    for check in checks:
        rule, facts = check['rule'], check['facts']
        focus = [rows[rid] for rid in check['focus']]
        r = focus[0]
        f = r['fields']
        reason = None
        if rule in ('13', '14', '15', '16', '17', '18', '19', '20'):
            reason = cross_route(rule, facts)
        elif not check['identity_conflict'] and r['role'] not in duplicate_roles:
            if rule == '01' and not facts['missing'] and facts.get('pathogen_review', {}).get('pathogen_name_is_not_automatic_issue') and trusted_fields(r, SCHEMAS['ae'][1][:11]):
                reason = '事件名称为含病原体的感染诊断表述，六项信息完整，不仅凭病原体名称判为事件名称不规范'
            elif rule == '01' and not facts['missing'] and not facts['terminology_review_required'] and trusted_fields(r, SCHEMAS['ae'][1][:11]):
                reason = '六项信息均已填写'
            elif rule == '02' and not facts['flags'] and trusted_fields(r, ('开始日期', '结束日期', '转归')):
                start, end = day(f['开始日期']), day(f['结束日期'])
                outcome = label(f['转归'])
                if start and outcome and (not f['结束日期'] or end):
                    reason = '起止日期及转归一致'
            elif rule == '03' and vaccination_table_complete and facts.get('status') == 'calculated' and facts['dose_matches'] and facts['phase_matches'] and trusted_fields(r, ('开始日期', '发生剂次', '发生阶段', '备注', '详细描述')) and not (f.get('备注') or f.get('详细描述')):
                if all(label(v['fields']['是否完成接种']) in ('是', '否') for v in vaccines[check['subject']]):
                    reason = '与实际接种剂次及阶段一致'
            elif rule == '04' and can_l0_exclude_rule04(r, facts, trusted_fields):
                reason = f'L0排除：1—3级征集性AE客观数值已直接满足分级表标准（{facts.get("grade_evidence_summary")}），且无详细描述或备注补充'
            elif rule == '05' and vaccination_table_complete and trusted_fields(r, ('开始日期', '相关性', '严重程度', '不良事件类型')):
                causality = facts.get('recorded_causality', '')
                dlast = facts.get('days_since_last_vaccination')
                if causality and causality not in ('无关', '肯定无关', '可能无关'):
                    reason = 'L0排除：相关性非“无关/可能无关”，不在阴性相关性依据核查范围'
                elif dlast is not None and (dlast > 7 or dlast < 0):
                    reason = f'L0排除：AE开始距最近一次接种{dlast}天，不在接种后0—7天窗口内'
                elif facts.get('negative_causality_within_7d') and not facts.get('r5a_in_scope'):
                    reason = 'L0排除（R5-A2收窄口径）：非征集性1—2级普通症状且判“可能无关”，不在相关性重点复核范围'
            elif rule == '07' and history_tables_healthy and not facts.get('history_available') and not facts.get('prior_med_available'):
                reason = 'L0排除：该受试者无既往病史及既往用药记录，不涉及既往疾病加重'
            elif rule == '08' and label(f.get('是否为严重不良事件（SAE）', '')) in ('是', '否') and not facts['non_sae_with_fields'] and not facts['sae_missing_fields'] and not facts['sae_open_end_review'] and trusted_fields(r, ('是否为严重不良事件（SAE）', 'SAE发生日期', 'SAE结束日期', 'SAE分类')):
                reason = '未发现本项规定的SAE标记与专属字段冲突'
            elif rule == '11' and facts.get('covered_by_concurrent_diagnosis_ae'):
                reason = f'L0排除：同次就诊/住院主事件（{facts.get("covered_by_concurrent_diagnosis_name")}，{facts.get("covered_by_concurrent_diagnosis_ae")}）已涵盖本次治疗与合并用药缺失核查，不按伴随症状重复拆条'
            elif rule == '11' and label(f.get('治疗情况', '')) in ('未治疗', '无', '未采取措施') and not facts.get('matched_medications') and not facts.get('subject_has_unresolved_links') and trusted_fields(r, ('治疗情况',)):
                reason = 'L0排除：AE记录未治疗，且无关联用药及未解析的用药关联'
            elif rule in ('06', '12') and len(focus) == 1:
                role = r['role']
                if not any(
                    x['type'] == 'read_failure' or
                    x['type'] in ('missing_table', 'missing_columns') and x.get('role') == role
                    for x in limits
                ) and role not in role_has_unassigned_records:
                    reason = '本检查范围内只有一条记录，无可比较的重复记录'
        if reason:
            completed.append({**check, 'tier': 'L0', 'status': '排除', 'reason': reason})
        else:
            review.append({**check, 'tier': assign_task_tier(check)})
    return review, completed


def build_rule_audit(tasks, script_checks, decisions=None, findings_by_rule=None):
    """Per-rule 20-rule coverage and outcome audit matrix."""
    matrix = {}
    for code in sorted(RULES):
        l0 = sum(1 for x in script_checks if x['rule'] == code)
        l1 = sum(1 for x in tasks if x['rule'] == code and x.get('tier') == 'L1')
        l2 = sum(1 for x in tasks if x['rule'] == code and x.get('tier') != 'L1')
        row = {'title': RULES[code], 'total': l0 + l1 + l2, 'L0_script_excluded': l0, 'L1_tasks': l1, 'L2_tasks': l2}
        if decisions is not None:
            tids = [x['task_id'] for x in tasks if x['rule'] == code]
            row['retained'] = sum(1 for tid in tids if decisions.get(tid, {}).get('status') == '保留')
            row['excluded'] = sum(1 for tid in tids if decisions.get(tid, {}).get('status') == '排除')
            row['unable_to_determine'] = sum(1 for tid in tids if decisions.get(tid, {}).get('status') == '无法判断')
            row['findings_count'] = (findings_by_rule or {}).get(code, 0)
        matrix[code] = row
    return matrix


def validate_finding_catalog(finding, catalog):
    """Validate optional catalog_key against finding-catalog.json; require override_reason on any deviation."""
    ckey = finding.get('catalog_key')
    if not ckey:
        return
    entries = (catalog or {}).get('entries', {})
    if ckey not in entries:
        raise ValueError('unknown catalog_key: ' + str(ckey))
    entry = entries[ckey]
    override = str(finding.get('override_reason', '')).strip()
    sev = finding.get('severity')
    if sev is not None and sev != entry['default_severity'] and not override:
        raise ValueError(
            f'catalog severity deviation for {ckey} ({sev} != {entry["default_severity"]}) requires override_reason'
        )
    expected_ids = [c['id'] for c in entry.get('default_clauses', [])]
    actual_ids = [c.get('id') for c in finding.get('clauses', [])]
    if expected_ids and actual_ids != expected_ids and not override:
        raise ValueError(
            f'catalog clause deviation for {ckey} ({actual_ids} != {expected_ids}) requires override_reason'
        )


def _check_single_finding_gates(task, finding, allowed_rids, rows_by_id, catalog, description_warnings):
    tid = task['task_id']
    if not finding.get('issue_key') or not finding.get('description') or not finding.get('severity_reason'):
        raise ValueError('finding lacks identity, description or severity basis')
    if finding.get('severity') not in ('严重', '中度', '轻微', '建议', None):
        raise ValueError('invalid severity')
    evidence = finding.get('evidence', [])
    if not evidence or not set(evidence) <= allowed_rids:
        raise ValueError('invalid finding evidence')
    if not any(rid in task['focus'] for rid in evidence):
        raise ValueError('finding does not cite task focus')
    if finding.get('severity') == '建议' and finding.get('clauses'):
        raise ValueError('suggestion cannot assert noncompliance')
    for clause in finding.get('clauses', []):
        validate_clause(clause)
    if not finding.get('clauses') and not finding.get('clause_limit'):
        raise ValueError('blank clause requires stated limitation')
    validate_finding_catalog(finding, catalog)
    # Symbolic Fact Veto gate (blocks factual contradictions & date-dose swaps)
    veto_errors = symbolic_fact_veto(task, finding, rows_by_id)
    if veto_errors:
        raise ValueError(f'symbolic fact veto failed for {tid} ({finding["issue_key"]}): ' + '；'.join(veto_errors))
    lint = check_descriptions.inspect_tiered(finding['description'], min_length=45, max_length=150, catalog=catalog)
    if lint['errors']:
        raise ValueError(f'description gate failed for {tid} ({finding["issue_key"]}): ' + '；'.join(lint['errors']))
    if lint['warnings']:
        description_warnings.append({
            'task_id': tid, 'issue_key': finding['issue_key'],
            'description': finding['description'], 'warnings': lint['warnings'],
        })


def validate_decisions(run, files, audit_review_path=None):
    if run.get('run_id') != digest({k: v for k, v in run.items() if k != 'run_id'}):
        raise ValueError('run evidence integrity check failed')
    tasks = {t['task_id']: t for t in run['tasks']}
    rows_by_id = {r['rid']: r for r in run['records']}
    batches_registry = run.get('batches') or {}
    catalog = load_catalog()
    decisions = {}
    decision_file_idx = {}
    pending_batch_excludes = {}
    description_warnings = []

    for f_idx, path in enumerate(files):
        batch = json.loads(Path(path).read_text(encoding='utf-8'))
        if batch.get('run_id') != run['run_id']:
            raise ValueError('decision run_id mismatch')
        seen_in_file = set()
        for be in batch.get('batch_excludes') or []:
            bid = be.get('batch_id', '')
            pending_batch_excludes[bid] = (f_idx, be)
        for d in batch.get('decisions', []):
            tid = d.get('task_id')
            if tid not in tasks or tid in seen_in_file:
                raise ValueError('unknown or duplicate task: ' + str(tid))
            seen_in_file.add(tid)
            decisions[tid] = json.loads(json.dumps(d))
            decision_file_idx[tid] = f_idx

    # If Red-Team Critic Subagent review is supplied, apply rejections/revisions before final gates
    if audit_review_path:
        apply_audit_review(decisions, audit_review_path)

    for tid, d in decisions.items():
        if d.get('status') not in ('保留', '排除', '无法判断') or not str(d.get('reason', '')).strip():
            raise ValueError('missing decision or reason: ' + tid)
        t = tasks[tid]
        if t['subject'].startswith('筛选:'):
            screen = t['subject'][3:]
            allowed = {r['rid'] for r in run['records'] if not r['subject'] and r['fields'].get('筛选号') == screen}
        else:
            allowed = {r['rid'] for r in run['records'] if r['subject'] == t['subject']}
        if not d.get('evidence') or not set(d['evidence']) <= allowed:
            raise ValueError('invalid decision evidence: ' + tid)
        findings = d.get('findings', [])
        if (d['status'] == '保留') != bool(findings):
            raise ValueError('retained decision requires findings; others must not contain findings')
        for f in findings:
            _check_single_finding_gates(t, f, allowed, rows_by_id, catalog, description_warnings)

    for bid, (be_fidx, be) in pending_batch_excludes.items():
        reason = str(be.get('reason', '')).strip()
        if bid not in batches_registry:
            raise ValueError('unknown batch_id in batch_excludes: ' + str(bid))
        bmeta = batches_registry[bid]
        if not bmeta.get('allow_batch_exclude'):
            raise ValueError('batch_exclude is forbidden for L1 high-risk batch: ' + bid)
        if not reason:
            raise ValueError('batch_exclude requires non-empty reason: ' + bid)
        explicit_ids = be.get('exclude_task_ids')
        if explicit_ids:
            bad = set(explicit_ids) - set(bmeta['task_ids'])
            if bad:
                raise ValueError(f'batch_exclude {bid} contains task_ids outside batch: {sorted(bad)}')
            targets = list(explicit_ids)
        else:
            targets = [tid for tid in bmeta['task_ids'] if tid not in decisions]
        for tid in targets:
            if tid in decisions:
                if decision_file_idx.get(tid) == be_fidx:
                    raise ValueError(f'batch_exclude {bid} overlaps with explicit decision: {tid}')
                continue
            t = tasks[tid]
            decisions[tid] = {
                'task_id': tid,
                'status': '排除',
                'reason': reason,
                'evidence': list(t['focus']),
                'findings': [],
                'batch_id': bid,
            }
    if set(decisions) != set(tasks):
        raise ValueError('Unreviewed tasks: ' + str(len(set(tasks) - set(decisions))))
    return decisions, description_warnings


def validate_clause(clause):
    """Validate identifier hierarchy in retained source, not medical applicability."""
    identifier = clause.get('id', '')
    if not clause.get('summary') or not clause.get('basis'):
        raise ValueError('clause needs summary and applicability basis')
    match = re.fullmatch(r'([一二三四五六七])\(([一二三四五六七八九十]+)\)(\d+)(?:\((\d+)\))?', identifier)
    if not match:
        raise ValueError('invalid clause identifier: ' + identifier)
    source = (Path(__file__).resolve().parent.parent / 'references/registration-inspection-text.md').read_text(encoding='utf-8')
    lines = source.splitlines()
    section = subsection = item = None
    found = False
    for line in lines:
        line = line.strip().replace('（', '(').replace('）', ')')
        m = re.match(r'^([一二三四五六七])、', line)
        if m:
            section, subsection, item = m[1], None, None
        m = re.match(r'^\(([一二三四五六七八九十]+)\)', line)
        if m:
            subsection, item = m[1], None
        m = re.match(r'^(\d+)[.．、]', line)
        if m:
            item = m[1]
            if (section, subsection, item) == match.groups()[:3] and match[4] is None:
                found = True
        m = re.match(r'^\((\d+)\)', line)
        if m and (section, subsection, item, m[1]) == match.groups():
            found = True
    if not found:
        raise ValueError('clause not located in source: ' + identifier)


def audit(args):
    """Pre-delivery audit gate: runs Symbolic Fact Veto + Linter and generates challenge_pack.md for Doubao's 4th Red-Team Critic Subagent."""
    run = json.loads(Path(args.run).read_text(encoding='utf-8'))
    decisions, description_warnings = validate_decisions(run, args.decisions)
    info = build_challenge_pack(run, decisions, args.out)
    info['description_warnings'] = len(description_warnings)
    print(dump(info))


def finalize(args):
    run = json.loads(Path(args.run).read_text(encoding='utf-8'))
    audit_review = getattr(args, 'audit_review', None)
    decisions, description_warnings = validate_decisions(run, args.decisions, audit_review_path=audit_review)
    tasks = {t['task_id']: t for t in run['tasks']}
    sites = sorted({r['fields'][key] for r in run['records'] for key in ('研究现场', '现场', '现场名称') if r['fields'].get(key)})
    output = {
        'run_id': run['run_id'], 'version': VERSION, 'discovery_time': args.discovered_at,
        'sites': {s: [] for s in sites}, 'pending': [], 'limitations': run['limitations'],
        'description_warnings': description_warnings,
        'script_checks': run.get('script_checks', []), 'decisions': list(decisions.values()),
    }
    merged = {}
    seen_subject_desc = {}
    findings_by_rule = Counter()
    for tid, d in sorted(decisions.items()):
        t = tasks[tid]
        for f in d.get('findings', []):
            key = (t['subject'], f['issue_key'])
            if key in merged:
                if merged[key]['finding'] != f:
                    raise ValueError('conflicting duplicate issue_key; consolidate decisions explicitly')
                merged[key]['tasks'].append(tid)
            else:
                norm_desc = re.sub(r'\s+', '', re.sub(r'^\s*待核实\s*[:：]?\s*', '', f['description']))
                desc_key = (t['subject'], norm_desc)
                if desc_key in seen_subject_desc:
                    raise ValueError(
                        f'duplicate finding description for {t["subject"]} across different issue_keys: '
                        f'{seen_subject_desc[desc_key]} vs {f["issue_key"]}'
                    )
                seen_subject_desc[desc_key] = f['issue_key']
                merged[key] = {'subject': t['subject'], 'rule': t['rule'], 'finding': f, 'tasks': [tid]}
                findings_by_rule[t['rule']] += 1
    records = {r['rid']: r for r in run['records']}
    duplicate_roles = {x['role'] for x in run['limitations'] if x['type'] == 'multiple_role_sheets_require_confirmation'}
    subject_assigned_site = {}
    for entry in merged.values():
        f, subject = entry['finding'], entry['subject']
        context = run['subjects'][subject]
        duplicate_source = any(records[rid]['role'] in duplicate_roles for rid in f['evidence'])
        if not context['site'] or context['identity_conflict'] or duplicate_source:
            output['pending'].append(entry)
            continue
        target_site = context['site']
        if subject in subject_assigned_site and subject_assigned_site[subject] != target_site:
            raise ValueError(f'cross-site subject duplication detected: {subject} in {subject_assigned_site[subject]} and {target_site}')
        subject_assigned_site[subject] = target_site
        output['sites'].setdefault(target_site, []).append({
            'issue_key': f['issue_key'], 'catalog_key': f.get('catalog_key', ''), 'tasks': entry['tasks'],
            'severity_pending_reason': f['severity_reason'] if f.get('severity') is None else '',
            'fields': {
                '问题发现时间': args.discovered_at,
                '研究号/筛选号': subject,
                '问题描述': re.sub(r'^\s*待核实\s*[:：]?\s*', '', f['description']),
                '问题程度': f.get('severity') or '',
                '不符合核查要点条例': '\n'.join(c['id'] + ' — ' + c['summary'] for c in f.get('clauses', [])),
            },
        })
    output['rule_audit'] = build_rule_audit(run['tasks'], run.get('script_checks', []), decisions=decisions, findings_by_rule=findings_by_rule)
    dest = Path(args.out)
    if dest.exists():
        raise ValueError('output exists; preserve prior audit')
    write_json(dest, output)
    print(dump({
        'published': False,
        'prepared_findings': sum(map(len, output['sites'].values())),
        'pending': len(output['pending']),
        'description_warnings': len(description_warnings),
    }))


def compare(args):
    left, right = [json.loads(Path(p).read_text(encoding='utf-8')) for p in (args.left, args.right)]
    if 'tasks' in left and 'tasks' in right:
        print(dump({k: left.get(k) == right.get(k) for k in ('run_id', 'records', 'subjects', 'tasks', 'batches', 'script_checks', 'basis', 'limitations')}))
        return
    ld = {x['task_id']: x for x in left['decisions']}
    rd = {x['task_id']: x for x in right['decisions']}
    changes = [{'task_id': key, 'left': ld.get(key), 'right': rd.get(key)} for key in sorted(ld.keys() | rd.keys()) if ld.get(key) != rd.get(key)]
    rule_diff = {}
    if left.get('rule_audit') and right.get('rule_audit'):
        for code in sorted(set(left['rule_audit']) | set(right['rule_audit'])):
            lc = (left['rule_audit'].get(code) or {}).get('findings_count', 0)
            rc = (right['rule_audit'].get(code) or {}).get('findings_count', 0)
            if lc != rc:
                rule_diff[code] = {'left': lc, 'right': rc, 'delta': rc - lc}
    print(dump({'same_run': left.get('run_id') == right.get('run_id'), 'decision_changes_count': len(changes), 'rule_findings_diff': rule_diff, 'decision_changes': changes}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('prepare')
    p.add_argument('--data', required=True)
    p.add_argument('--out', required=True)
    p.add_argument('--cutoff', required=True)
    p.add_argument('--protocol', action='append')
    p.set_defaults(func=prepare)

    p = sub.add_parser('audit')
    p.add_argument('--run', required=True)
    p.add_argument('--decisions', required=True, nargs='+')
    p.add_argument('--out', required=True)
    p.set_defaults(func=audit)

    p = sub.add_parser('finalize')
    p.add_argument('--run', required=True)
    p.add_argument('--decisions', required=True, nargs='+')
    p.add_argument('--audit-review', default=None, help='可选：红队质检子智能体输出的 audit_review.json')
    p.add_argument('--discovered-at', required=True)
    p.add_argument('--out', required=True)
    p.set_defaults(func=finalize)

    p = sub.add_parser('compare')
    p.add_argument('--left', required=True)
    p.add_argument('--right', required=True)
    p.set_defaults(func=compare)

    args = parser.parse_args()
    if hasattr(args, 'cutoff'):
        dt.date.fromisoformat(args.cutoff)
    if hasattr(args, 'discovered_at'):
        dt.datetime.fromisoformat(args.discovered_at)
    args.func(args)


if __name__ == '__main__':
    main()
