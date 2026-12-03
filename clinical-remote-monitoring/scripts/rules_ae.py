"""Rules 01-08 (Adverse Event rules): AE completeness, dates/outcomes, dose/phase, grading (v3.0 numeric & composite support), causality (R5-A2), duplicates, history aggravation, and internal SAE fields."""
import datetime as dt
import re

from clinical_tagger import (
    evaluate_ae_grade_support,
    get_solicited_symptoms,
    load_clinical_kb,
    parse_grade_number,
)
from ingest import day, event_name, label, number, sym_class, trusted_fields


def pathogen_facts(name):
    """Separate a diagnosis containing a pathogen from a pathogen/test result only."""
    text = (name or '').strip()
    contains_pathogen = bool(re.search(r'病毒|细菌|支原体|衣原体|真菌|病原体|血清型', text))
    diagnosis_expression = bool(re.search(r'感染|肺炎|支气管炎|咽峡炎|咽炎|腹泻|脑炎|脑膜炎|败血症|脓毒症|皮疹|发热', text))
    test_result_only = bool(re.search(r'阳性|阴性|检出|核酸|抗原|抗体|培养|血清型', text))
    return {
        'contains_pathogen': contains_pathogen,
        'diagnosis_expression': diagnosis_expression,
        'pathogen_or_test_only': contains_pathogen and not diagnosis_expression,
        'test_result_wording': test_result_only,
        'pathogen_name_is_not_automatic_issue': contains_pathogen and diagnosis_expression,
        'requires_clinical_corroboration_before_query': contains_pathogen and not diagnosis_expression,
        'other_infection_aes_are_not_linkage_evidence': True,
    }


def dose_facts(a, vaccines):
    f = a['fields']
    start = day(f.get('开始日期', ''))
    times = []
    incomplete = False
    for r in vaccines:
        if label(r['fields'].get('是否完成接种', '')) != '是':
            continue
        date = day(r['fields'].get('接种时间', ''))
        if date is None:
            incomplete = True
            continue
        times.append({
            'rid': r['rid'],
            'date': date.isoformat(),
            'dose': number(r['fields'].get('剂次')),
            'delta_days': (start - date).days if start else None,
        })
    eligible = [t for t in times if t['delta_days'] is not None and t['delta_days'] >= 0]
    facts = {'vaccinations': times, 'recorded_dose': f.get('发生剂次'), 'recorded_phase': f.get('发生阶段')}
    all_dates = sorted(t['date'] for t in times)
    if all_dates and start:
        facts['first_vaccination_date'] = all_dates[0]
        facts['before_first_vaccination'] = start.isoformat() < all_dates[0]
        nearest_date = min(all_dates, key=lambda d: abs((start - dt.date.fromisoformat(d)).days))
        facts['days_from_nearest_vaccination'] = (start - dt.date.fromisoformat(nearest_date)).days
    if not start or incomplete or not eligible:
        facts['status'] = 'unknown'
        return facts
    nearest = min(t['delta_days'] for t in eligible)
    selected = [t for t in eligible if t['delta_days'] == nearest]
    last = min(eligible, key=lambda t: t['delta_days'])
    facts['days_since_last_vaccination'] = last['delta_days']
    facts['last_vaccination_date'] = last['date']
    phase = '0-14天' if nearest <= 14 else '15-30天' if nearest <= 30 else '30天外'
    facts.update(expected_phase=phase, candidate_vaccinations=selected)
    note_text = (f.get('备注', '') or '') + ' ' + (f.get('详细描述', '') or '')
    pre_vac_hint = bool(re.search(r'接种前|免前|入组前', note_text))
    if len(selected) != 1 or selected[0]['dose'] is None or (nearest == 0 and pre_vac_hint):
        facts['status'] = 'same_day_or_ambiguous_review'
    else:
        facts.update(
            expected_dose=selected[0]['dose'],
            dose_matches=number(f.get('发生剂次')) == selected[0]['dose'],
            phase_matches=f.get('发生阶段') == phase,
            status='calculated',
        )
    return facts


def grade_facts(a, subject_aes=None):
    f = a['fields']
    name = event_name(a)
    facts = {'event': name, 'recorded': f.get('严重程度'), 'requires_semantic_review': True}
    no_four = {'疼痛', '触痛', '瘙痒', '疲劳', '婴儿哭闹', '精神萎靡', '头痛', '恶心', '肌痛', '咳嗽', '寒战', '皮疹'}
    supported = no_four | {'硬结', '肿胀', '红晕', '发热（腋温）', '发热', '腹泻', '呕吐', '食欲减退', '关节痛', '惊厥发作', '超敏反应'}
    facts['listed_event'] = name in supported
    severity_words = re.match(r'^(轻度|中度|重度|极重度|危重)', name)
    facts['severity_in_term'] = severity_words[1] if severity_words else None
    if name in no_four:
        facts['allowed_grades'] = [1, 2, 3]
    if name == '超敏反应':
        facts['allowed_grades'] = [3, 4]
    if name in ('发热', '发热（腋温）'):
        temp = number(f.get('最高体温（℃）'))
        facts['temperature'] = temp
        if temp is not None and temp >= 37.5:
            facts['temperature_grade_candidates'] = [1] if temp < 38 else [2] if temp < 39.5 else [3, 4]
        facts['grade4_requires_daily_temperature_evidence'] = True
    if name in ('硬结', '肿胀', '红晕'):
        mm = number(f.get('最大直径（mm）'))
        if mm is not None and mm >= 0:
            facts['diameter_cm'] = mm / 10
            facts['diameter_only_grade'] = 1 if mm < 25 else 2 if mm < 50 else 3
            facts['other_clinical_criteria_may_raise_grade'] = True
    if name in ('腹泻', '呕吐'):
        frequency = number(f.get('发生频率（次/天）'))
        facts['recorded_frequency_per_day'] = frequency
        facts['confirm_24_hour_interval_and_clinical_conditions'] = True
        if frequency is not None and frequency >= 0 and frequency.is_integer():
            if name == '腹泻':
                facts['frequency_component_grade'] = 1 if 3 <= frequency <= 4 else 2 if 5 <= frequency <= 7 else 3 if frequency > 7 else None
            else:
                facts['frequency_component_grade'] = 1 if 1 <= frequency <= 2 else 2 if 3 <= frequency <= 5 else 3 if frequency >= 6 else None
            facts['frequency_alone_is_not_final_grade'] = True
    support = evaluate_ae_grade_support(a, facts, subject_aes or [])
    facts.update(support)
    return facts


def can_l0_exclude_rule04(record, facts, trusted_fn=trusted_fields):
    """L0 zero-risk exclusion for Rule 04: Grade 1-3 solicited AEs with exact numeric match and no note/detail."""
    f = record['fields']
    kind = label(f.get('不良事件类型', ''))
    if kind != '征集性不良事件':
        return False
    if not facts.get('listed_event') or facts.get('severity_in_term'):
        return False
    if (f.get('详细描述', '') or '').strip() or (f.get('备注', '') or '').strip():
        return False
    if not trusted_fn(record, ('不良事件类型', '严重程度', '详细描述', '备注')):
        return False
    grade_num = parse_grade_number(f.get('严重程度', ''))
    if grade_num not in (1, 2, 3):
        return False
    return bool(facts.get('numeric_supports_grade'))


def build_rule02_drafts(subject, record, flags, event_title, catalog):
    """Plan D2: Deterministic draft findings for Rule 02 (AE date vs outcome)."""
    entries = (catalog or {}).get('entries', {})
    ckey = '02_ae_date_outcome_conflict'
    entry = entries.get(ckey, {})
    lbl = entry.get('label', 'AE日期与转归矛盾')
    f = record['fields']
    start, end = f.get('开始日期', ''), f.get('结束日期', '')
    outcome = label(f.get('转归', ''))
    drafts = []
    for fl in flags:
        if fl == 'recovered_missing_end':
            desc = f'{subject} {lbl}：通用不良事件一览表“{event_title}”（开始于{start}）转归为“{outcome}”，但未填写结束日期。请核实结束日期或转归状态。'
        elif fl == 'non_recovered_with_end':
            desc = f'{subject} {lbl}：通用不良事件一览表“{event_title}”转归为“{outcome}”，但填写了结束日期{end}。请核实转归状态或结束日期。'
        elif fl == 'end_before_start':
            desc = f'{subject} {lbl}：通用不良事件一览表“{event_title}”结束日期{end}早于开始日期{start}。请核实起止日期。'
        else:
            continue
        drafts.append({
            'flag': fl,
            'catalog_key': ckey,
            'issue_key': f'{subject}|02|{record["rid"]}|{fl}',
            'draft_description': desc,
            'default_severity': entry.get('default_severity', '轻微'),
            'default_clauses': entry.get('default_clauses', []),
        })
    return drafts


def build_rule05_facts(a, group, dose, refs, diagnosis_match_fn):
    """Build Rule 05 facts with R5-A2 narrowing and explicit separation of prior cause meds vs linked treatment meds."""
    f = a['fields']
    name = event_name(a)
    start, end = day(f.get('开始日期', '')), day(f.get('结束日期', ''))
    symptom_type = f.get('症状类型', '')
    local = '接种部位' in symptom_type and '非接种部位' not in symptom_type
    solicited = label(f.get('不良事件类型', '')) == '征集性不良事件'
    causality = label(f.get('相关性', ''))
    delta = dose.get('days_from_nearest_vaccination')
    grade = f.get('严重程度', '')
    sae_flag = label(f.get('是否为严重不良事件（SAE）', ''))
    ae_class = sym_class(name)

    history_matches = []
    for h in group['history']:
        hname = h['fields'].get('疾病名称', '')
        htext = ' '.join([hname, h['fields'].get('详细描述', ''), h['fields'].get('备注', '')]).strip()
        same_text = bool(hname and (hname in name or name in hname))
        if htext and ((ae_class and sym_class(htext) == ae_class) or same_text):
            history_matches.append({
                'rid': h['rid'], 'name': hname,
                'start': h['fields'].get('开始日期', ''),
                'end': h['fields'].get('结束日期', ''),
                'ongoing': h['fields'].get('是否持续', ''),
            })

    similar_ae = []
    concurrent_other_aes = []
    for other in group['ae']:
        if other['rid'] == a['rid']:
            continue
        of = other['fields']
        oname = event_name(other)
        otext = ' '.join([of.get('症状类型', ''), of.get('征集性症状/体征', ''), of.get('非征集性不良事件/SAE/AESI名称', ''), of.get('详细描述', '')])
        other_start = day(of.get('开始日期', ''))
        other_end = day(of.get('结束日期', ''))
        if start and other_start and start <= (other_end or other_start) and other_start <= (end or start):
            concurrent_other_aes.append({
                'rid': other['rid'], 'name': oname,
                'start': of.get('开始日期', ''), 'end': of.get('结束日期', ''),
                'grade': of.get('严重程度', ''),
            })
        same_text = bool(oname and (oname in name or name in oname))
        if same_text or (ae_class and sym_class(otext) == ae_class):
            relation = (
                'prior' if other_start and start and other_start < start
                else 'concurrent' if other_start and start and other_start == start
                else 'later'
            )
            similar_ae.append({
                'rid': other['rid'], 'name': oname,
                'start': of.get('开始日期', ''), 'end': of.get('结束日期', ''),
                'grade': of.get('严重程度', ''), 'causality': of.get('相关性', ''),
                'relation_to_index': relation,
            })

    meds_at_onset = []
    post_onset_medications = []
    linked_treatment_medications = []
    for m in group['med']:
        mf = m['fields']
        mstart, mend = day(mf.get('开始日期', '')), day(mf.get('结束日期', ''))
        indication = mf.get('适应症', '') or ''
        linked_to_index = any(x.get('record') == a['rid'] for x in refs.get(m['rid'], []))
        if not linked_to_index and name and name in (mf.get('相关不良事件编号', '') or ''):
            linked_to_index = True
        if linked_to_index:
            linked_treatment_medications.append({
                'rid': m['rid'],
                'name': mf.get('药物通用名称', ''),
                'start': mf.get('开始日期', ''),
                'end': mf.get('结束日期', ''),
                'indication': indication,
            })
        if not start or not mstart:
            continue
        item = {
            'rid': m['rid'], 'name': mf.get('药物通用名称', ''),
            'start': mf.get('开始日期', ''), 'end': mf.get('结束日期', ''),
            'indication': indication, 'linked_to_index_ae': linked_to_index,
            'is_for_ae': '不良事件' in indication or 'AE' in indication.upper(),
            'days_from_event': (mstart - start).days,
        }
        if mstart <= start and (not mend or mend >= start):
            meds_at_onset.append(item)
        elif mstart > start:
            post_onset_medications.append(item)

    potential_alternative_medications = [
        x for x in meds_at_onset if not x['is_for_ae'] and not x['linked_to_index_ae']
    ]
    infection_label = bool(re.search(
        r'感染|病毒|细菌|支原体|衣原体|肺炎|支气管炎|咽峡炎|咽炎|上呼吸道|泌尿道|水痘|麻疹|流感|手足口|疱疹',
        ' '.join([name, f.get('详细描述', '') or '', f.get('备注', '') or '']),
    ))

    kb_policy = (load_clinical_kb().get('r5a2_policy') or {})
    min_grade_nonsol = int(kb_policy.get('min_grade_for_nonsolicited_possibly_unrelated', 3))
    dlast = dose.get('days_since_last_vaccination')
    within7 = dlast is not None and 0 <= dlast <= int(kb_policy.get('window_days_max', 7))
    negative = causality in ('无关', '肯定无关', '可能无关')
    negative_within7 = within7 and negative
    grade_num = parse_grade_number(grade)
    is_solicited_or_listed = local or solicited or (name in get_solicited_symptoms())
    grade_ge_3_or_sae = (grade_num is not None and grade_num >= min_grade_nonsol) or (sae_flag == '是')
    is_strictly_unrelated = causality in ('无关', '肯定无关')

    # R5-A2: non-solicited 1-2级 mild outpatient/self-med symptoms (e.g. 流涕, 消化不良, 腹胀) marked 可能无关 are L0-excluded
    r5a_in_scope = negative_within7 and (is_solicited_or_listed or grade_ge_3_or_sae or is_strictly_unrelated)
    medication_review_candidate = r5a_in_scope and not potential_alternative_medications and not infection_label

    other_vaccines = []
    if start:
        for v in group['cvac']:
            vd = day(v['fields'].get('接种日期', ''))
            if vd and 0 <= (start - vd).days <= 30:
                other_vaccines.append({
                    'rid': v['rid'], 'name': v['fields'].get('疫苗名称', ''),
                    'date': vd.isoformat(), 'days_before_event': (start - vd).days,
                })

    sae_reports = []
    for s in group['sae_context']:
        sf = s['fields']
        diagnosis = sf.get('SAE的医学术语（诊断）', '')
        levels = [diagnosis_match_fn(name, f.get('详细描述', ''), diagnosis)] if diagnosis else []
        if 'exact' in levels or 'partial' in levels:
            sae_reports.append({
                'rid': s['rid'], 'sameId': sf.get('sameId', ''),
                'diagnosis': diagnosis, 'report_type': sf.get('报告类型', ''),
                'report_date': sf.get('报告时间', ''), 'causality': sf.get('相关性', ''),
            })

    return {
        'medical_review': True,
        'requires_project_protocol': True,
        'standard': 'NMPA 2024年第31号通告 药物临床试验不良事件相关性评价技术指导原则（试行）',
        'event': name,
        'event_start': f.get('开始日期', ''),
        'event_end': f.get('结束日期', ''),
        'recorded_causality': causality,
        'normalized_causality': re.sub(r'^\d+\.\s*', '', causality),
        'grade': grade,
        'is_sae': sae_flag == '是',
        'symptoms': f.get('症状类型', ''),
        'is_local': local,
        'is_solicited': solicited,
        'days_from_vaccination': delta,
        'vaccinations': dose.get('vaccinations', []),
        'last_vaccination_date': dose.get('last_vaccination_date', ''),
        'days_since_last_vaccination': dlast,
        'within_7d_after_vaccination': within7,
        'negative_causality_within_7d': negative_within7,
        'grade_number': grade_num,
        'is_solicited_or_listed': is_solicited_or_listed,
        'grade_ge_3_or_sae': grade_ge_3_or_sae,
        'grade_ge_2_or_sae': (grade_num is not None and grade_num >= 2) or (sae_flag == '是'),
        'is_strictly_unrelated': is_strictly_unrelated,
        'r5a_in_scope': r5a_in_scope,
        'before_first_vaccination': dose.get('before_first_vaccination'),
        'history_matches': history_matches,
        'similar_ae': similar_ae,
        'concurrent_other_aes': concurrent_other_aes,
        'active_medications': meds_at_onset,
        'prior_concomitant_medications': meds_at_onset,
        'post_onset_medications': post_onset_medications,
        'potential_alternative_medications': potential_alternative_medications,
        'linked_treatment_medications': linked_treatment_medications,
        'infection_or_pathogen_label': infection_label,
        'subject_medication_records': len(group['med']),
        'medication_review_candidate': medication_review_candidate,
        'other_vaccines': other_vaccines,
        'sae_reports': sae_reports,
        'ae_rationale_text': (f.get('备注', '') or '') + (f.get('详细描述', '') or ''),
        'unrelated_with_temporal_candidate': causality == '无关' and delta is not None and 0 <= delta <= 30,
        'do_not_use_severity_or_sae_to_infer_causality': True,
    }
