"""Rules 09-12 & 16 (Medication & Concomitant Vaccine rules): KB-driven Rule 09 risk engine, Rule 10 routine supplement ongoing handling, Rule 11 treatment alignment, Rule 12 duplicates, Rule 16 vaccine quality."""
from collections import Counter, defaultdict
import re

from clinical_tagger import (
    classify_dosage_form,
    evaluate_liquid_mass_unit,
    evaluate_route_compatibility,
    is_routine_supplement,
    load_clinical_kb,
)
from ingest import day, event_name, label, number

UNIT_ALIASES = {
    'ml': 'ml', '毫升': 'ml',
    'g': 'g', '克': 'g',
    'mg': 'mg', '毫克': 'mg',
    'ug': 'ug', 'μg': 'ug', 'mcg': 'ug', '微克': 'ug',
    'iu': 'iu', 'u': 'u', '万iu': '万iu', '万单位': '万iu',
    '袋': '包', '包': '包',
    '粒': '粒', '丸': '丸', '片': '片', '贴': '贴', '支': '支', '喷': '喷', '滴': '滴',
}


def norm_drug_name(name):
    s = re.sub(r'[（(][^）)]*[）)]', '', (name or '').strip())
    return re.sub(r'\s+', '', s).lower()


def normalize_unit(raw_unit):
    key = re.sub(r'\s+', '', (raw_unit or '').strip()).lower()
    return UNIT_ALIASES.get(key, key)


def parse_dose(raw):
    text = (raw or '').strip()
    if not text or text in ('适量', '不详', '未知', '按需'):
        return None, text, ''
    frac = re.match(r'^\s*(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)\s*(.*)$', text)
    if frac and float(frac.group(2)) != 0:
        val = float(frac.group(1)) / float(frac.group(2))
        raw_unit = frac.group(3).strip()
        return val, raw_unit, normalize_unit(raw_unit)
    m = re.match(r'^\s*(\d+(?:\.\d+)?)\s*(.*)$', text)
    if m:
        val = float(m.group(1))
        raw_unit = m.group(2).strip()
        return val, raw_unit, normalize_unit(raw_unit)
    return None, text, ''


def build_med_dataset_modes(records):
    """Compute dataset-wide (normalized_drug, norm_unit) dose modes for Rule 09 L1 clues."""
    unit_counts = defaultdict(Counter)
    val_counts = defaultdict(Counter)
    for r in records:
        if r['role'] != 'med':
            continue
        f = r['fields']
        dname = norm_drug_name(f.get('药物通用名称', ''))
        if not dname:
            continue
        val, raw_unit, nunit = parse_dose(f.get('剂量/次', ''))
        if nunit:
            unit_counts[dname][nunit] += 1
        if val is not None and val > 0 and nunit:
            val_counts[(dname, nunit)][val] += 1
    unit_mode = {k: v.most_common(1)[0][0] for k, v in unit_counts.items() if sum(v.values()) >= 2}
    value_mode = {}
    for k, counter in val_counts.items():
        if sum(counter.values()) >= 2:
            value_mode[k] = counter.most_common(1)[0][0]
    return unit_mode, value_mode


def _are_units_clinically_interchangeable(form_info, units_set, has_invalid_liquid_mass):
    """Honor Rule 09 non-query boundaries: inhalation ampoules (mg/ml/支), oral solid package-vs-weight (g/mg vs 包/袋/片/粒/丸), and valid active-mass oral liquids."""
    if len(units_set) <= 1:
        return True
    if form_info['is_inhalation'] and units_set <= {'mg', 'g', 'ml', '支'}:
        return True
    if form_info['is_oral'] and not form_info['is_liquid'] and units_set <= {'g', 'mg', '包', '片', '粒', '丸', '支'}:
        return True
    if form_info['is_liquid'] and not has_invalid_liquid_mass and units_set <= {'ml', '支', 'g', 'mg'}:
        return True
    if form_info['is_topical'] and units_set <= {'贴', '剂', '包', 'g'}:
        return True
    return False


def rule09_risk_signals(med_record, subject_meds, dataset_unit_mode, dataset_value_mode):
    """Deterministic L1 risk pre-screening signals for Rule 09 powered by config/clinical_kb.json."""
    kb = load_clinical_kb()
    nonstandard_re = re.compile(kb.get('nonstandard_unit_regex') or r'wiu|%|％', re.IGNORECASE)
    vague_re = re.compile(
        kb.get('vague_drug_name_regex') or (
            r'^(?:肌注药物|口服药物|静脉药物|静滴药物|退烧药|退热药|消炎药|消炎针|止咳药|感冒药|抗病毒药|抗菌药|自配药|中药|中成药|不明|未知)$|'
            r'抑菌喷剂|口腔喷剂|(?:^|[^a-zA-Z])(?:VB\d+|VC|VD\d*|VA|VE)(?![a-zA-Z])'
        ),
        re.IGNORECASE,
    )

    f = med_record['fields']
    name = (f.get('药物通用名称', '') or '').strip()
    nname = norm_drug_name(name)
    dose_raw = (f.get('剂量/次', '') or '').strip()
    route = (f.get('给药途径', '') or '').strip()
    route_detail = (f.get('其他给药途径', '') or f.get('若“其他”，请说明', '') or '').strip()
    note = (f.get('备注', '') or '').strip()

    val, raw_unit, nunit = parse_dose(dose_raw)
    form_info = classify_dosage_form(name)
    flags = []
    details = {}

    # 1. Nonstandard or missing unit
    if raw_unit and nonstandard_re.search(raw_unit):
        flags.append('nonstandard_unit')
        details['nonstandard_unit'] = dose_raw
    elif val is not None and not raw_unit:
        flags.append('dose_unit_missing')
        details['dose_unit_missing'] = dose_raw

    # 2. Liquid dosage form recorded with mass unit (distinguishing valid active-mass vs implausible mass/unit error)
    liq_status, liq_info = evaluate_liquid_mass_unit(name, val, raw_unit, nunit)
    if liq_status == 'liquid_form_mass_unit':
        flags.append('liquid_form_mass_unit')
        details['liquid_form_mass_unit'] = liq_info
    elif liq_status == 'valid_active_mass':
        details['valid_active_mass'] = liq_info

    # 3. Same-subject same-drug cross-unit and >=4x dose outlier
    same_parsed = []
    any_invalid_liquid_mass = (liq_status == 'liquid_form_mass_unit')
    for other in subject_meds:
        oname = (other['fields'].get('药物通用名称', '') or '').strip()
        if not nname or norm_drug_name(oname) != nname:
            continue
        oval, oraw_u, onunit = parse_dose(other['fields'].get('剂量/次', ''))
        oliq_status, _ = evaluate_liquid_mass_unit(oname, oval, oraw_u, onunit)
        if oliq_status == 'liquid_form_mass_unit':
            any_invalid_liquid_mass = True
        same_parsed.append({
            'rid': other['rid'],
            'start': other['fields'].get('开始日期', ''),
            'end': other['fields'].get('结束日期', ''),
            'dose': other['fields'].get('剂量/次', ''),
            'val': oval, 'raw_unit': oraw_u, 'nunit': onunit,
        })

    distinct_units = sorted({
        x['nunit'] for x in same_parsed
        if x['nunit'] and x['nunit'] not in ('适量', '不详', '未知', '按需')
        and not (x['raw_unit'] and nonstandard_re.search(x['raw_unit']))
    })
    if len(distinct_units) > 1 and not _are_units_clinically_interchangeable(form_info, set(distinct_units), any_invalid_liquid_mass):
        flags.append('same_drug_unit_mismatch')
        details['same_drug_unit_mismatch'] = distinct_units

    if val is not None and val > 0 and nunit and liq_status != 'valid_active_mass':
        same_unit_others = [
            x for x in same_parsed
            if x['nunit'] == nunit and x['val'] is not None and x['val'] > 0 and x['rid'] != med_record['rid']
        ]
        if same_unit_others:
            ratios = [max(val / x['val'], x['val'] / val) for x in same_unit_others]
            max_ratio = max(ratios)
            if max_ratio >= 4.0:
                flags.append('same_drug_dose_outlier')
                details['same_drug_dose_outlier'] = {
                    'current_dose': dose_raw,
                    'max_ratio': round(max_ratio, 2),
                    'comparisons': [{'rid': x['rid'], 'start': x['start'], 'dose': x['dose']} for x in same_unit_others],
                }
        mode_val = dataset_value_mode.get((nname, nunit))
        if mode_val and mode_val > 0:
            ds_ratio = max(val / mode_val, mode_val / val)
            if ds_ratio >= 5.0:
                flags.append('dataset_drug_dose_outlier')
                details['dataset_drug_dose_outlier'] = {
                    'current_dose': dose_raw,
                    'dataset_mode': f'{mode_val:g}{nunit}',
                    'ratio': round(ds_ratio, 2),
                }

    # 4. Dosage form vs route compatibility (penetrates '其他' explanation and honors clinical allowlists)
    route_status, route_info = evaluate_route_compatibility(name, route, route_detail, note)
    if route_status == 'dosage_form_route_conflict':
        flags.append('dosage_form_route_conflict')
        details['dosage_form_route_conflict'] = route_info
    elif route_status == 'other_route_unexplained':
        flags.append('other_route_unexplained')
        details['other_route_unexplained'] = route_info
    elif route_status == 'compatible_oral_injectable':
        details['clinical_route_note'] = route_info

    # 5. Vague/abbreviated/unidentifiable drug name (excludes 1-char typo like 干混悬液)
    if name and vague_re.search(name):
        if not ('自配' in note and '自配' in name):
            flags.append('name_needs_review')
            details['name_needs_review'] = {'name': name, 'note': note}

    same_history_str = '; '.join(
        f'{x["start"]}:{x["dose"]}' for x in sorted(same_parsed, key=lambda item: item['start'] or '')
    )

    return {
        'dosage_form_category': form_info['category'],
        'is_routine_supplement': is_routine_supplement(name),
        'dose_value': val,
        'dose_unit_raw': raw_unit,
        'dose_unit_norm': nunit,
        'risk_flags': flags,
        'risk_details': details,
        'dataset_unit_mode': dataset_unit_mode.get(nname, ''),
        'same_drug_history': same_history_str,
    }


def medication_time(m, a):
    """Rule 10 medication vs AE temporal alignment with routine infant supplement exemption."""
    mf, af = m['fields'], a['fields']
    ms, me, start, end = map(day, (mf.get('开始日期', ''), mf.get('结束日期', ''), af.get('开始日期', ''), af.get('结束日期', '')))
    drug_name = mf.get('药物通用名称', '')
    routine_supp = is_routine_supplement(drug_name)
    facts = {
        'ae': a['rid'],
        'start_delta_days': (ms - start).days if ms and start else None,
        'end_delta_days': (me - end).days if me and end else None,
        'is_routine_supplement': routine_supp,
    }
    reasons = []
    if not ms or not start:
        facts.update(status='unknown', reasons=['start_date_unavailable'])
        return facts
    if me and me < ms:
        facts.update(status='unknown', reasons=['medication_dates_inconsistent'])
        return facts
    if ms < start:
        reasons.append('medication_before_ae')
    if af.get('结束日期') and not end:
        facts.update(status='fail' if reasons else 'unknown', reasons=reasons + ['partial_or_invalid_ae_end'])
        return facts
    if not end:
        facts.update(status='fail' if reasons else 'pass', reasons=reasons, end_check='not_applicable')
        return facts
    if ms > end:
        facts['start_after_ae_end_days'] = (ms - end).days
        reasons.append('medication_started_after_ae_end')
    if not me:
        is_ongoing = label(mf.get('是否持续', '')) == '是'
        if is_ongoing and routine_supp and not reasons:
            # Routine daily infant supplement (e.g. 维生素AD滴剂) continuing after acute AE ends is clinically normal
            facts.update(status='pass', reasons=['routine_supplement_ongoing'], end_check='exempt_routine_supplement')
            return facts
        facts.update(
            status='fail' if reasons else 'unknown',
            reasons=reasons + (['verify_ongoing_treatment'] if is_ongoing else ['medication_end_unavailable']),
        )
        return facts
    if (me - end).days > 7:
        reasons.append('medication_end_exceeds_7_days')
    facts.update(status='fail' if reasons else 'pass', reasons=reasons)
    return facts


def links_for(m, aes):
    value = m['fields'].get('相关不良事件编号', '')
    refs = []
    for token in re.split(r'[,，](?=\s*\d+(?:\.0)?-)', value):
        dates = re.findall(r'\d{4}-\d{2}-\d{2}', token)
        prefix = re.match(r'\s*(\d+)(?:\.0)?-', token)
        exact, candidates = [], []
        if dates and prefix:
            name = token[prefix.end():token.find(dates[0])].rstrip('-')
            candidates = [
                a for a in aes
                if number(a['fields'].get('不良事件的ID')) == int(prefix.group(1))
                and a['fields'].get('开始日期') == dates[0]
            ]
            exact = [
                a for a in candidates
                if event_name(a) == name and a['fields'].get('结束日期', '') == (dates[1] if len(dates) > 1 else '')
            ]
        refs.append({
            'text': token,
            'status': 'exact' if len(exact) == 1 else 'unresolved',
            'record': exact[0]['rid'] if len(exact) == 1 else None,
            'candidates': [a['rid'] for a in candidates],
        })
    return refs


def cvac_facts(r, unit_mode, value_mode):
    f = r['fields']
    name, typ, route, dose = (f.get(k, '') for k in ('疫苗名称', '疫苗类型', '接种途径', '接种剂量'))
    mismatches = []
    if ('五联' in name or '百白破灭活脊髓灰质炎' in name) and route and '注射' not in route:
        mismatches.append('联合疫苗应为注射途径')
    if '脊灰' in name and '减毒' in (name + typ) and route and '口服' not in route:
        mismatches.append('脊灰减毒活疫苗应为口服途径')
    if '轮状' in name and route and '口服' not in route:
        mismatches.append('轮状病毒疫苗应为口服途径')
    m = re.match(r'^\s*([\d.]+)\s*(.*)$', dose)
    value, unit = (float(m[1]), m[2].strip()) if m else (None, dose.strip())
    outliers = []
    if not unit:
        outliers.append('dose_unit_missing')
    mode_unit = unit_mode.get(name)
    if mode_unit and unit and unit != mode_unit:
        outliers.append('dose_unit_differs_from_same_vaccine_mode:' + mode_unit)
    mode_value = value_mode.get((name, unit))
    if value is not None and mode_value and (value > mode_value * 10 or value < mode_value / 10):
        outliers.append('dose_magnitude_differs_from_same_vaccine_mode')
    return {
        'name': name, 'type': typ, 'route': route, 'dose': dose,
        'dose_value': value, 'dose_unit': unit,
        'route_mismatches': mismatches, 'dose_outliers': outliers,
        'same_name_variants_are_not_issues': True,
    }
