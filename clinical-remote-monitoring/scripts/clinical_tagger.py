"""Layer 2A (Clinical Semantic Tagger): Declarative knowledge-base driven medical tagging for AEs and Medications."""
import json
import re
from pathlib import Path

from ingest import day, event_name, label, number

_KB_CACHE = None


def load_clinical_kb(reload_kb=False):
    global _KB_CACHE
    if _KB_CACHE is not None and not reload_kb:
        return _KB_CACHE
    kb_path = Path(__file__).resolve().parent.parent / 'config' / 'clinical_kb.json'
    if kb_path.exists():
        _KB_CACHE = json.loads(kb_path.read_text(encoding='utf-8'))
    else:
        _KB_CACHE = {}
    return _KB_CACHE


def get_solicited_symptoms():
    kb = load_clinical_kb()
    items = kb.get('solicited_symptoms') or [
        '疼痛', '触痛', '瘙痒', '硬结', '肿胀', '红晕', '红斑',
        '发热', '发热（腋温）', '腹泻', '呕吐', '皮疹', '咳嗽',
        '疲劳', '婴儿哭闹', '精神萎靡', '头痛', '恶心', '肌痛',
        '寒战', '食欲减退', '关节痛', '超敏反应', '惊厥发作',
    ]
    return set(items)


def is_lab_abnormality_ae(record_or_name, detail='', note=''):
    """Identify pure laboratory test abnormalities (e.g. 嗜酸性粒细胞计数升高, 白细胞升高) that parents cannot observe on diary/contact cards."""
    if isinstance(record_or_name, dict):
        f = record_or_name.get('fields', {})
        kind = label(f.get('不良事件类型', ''))
        if kind == '征集性不良事件':
            return False
        name = event_name(record_or_name)
    else:
        name = str(record_or_name or '').strip()
    if not name or name in get_solicited_symptoms():
        return False
    kb = load_clinical_kb()
    patterns = kb.get('lab_abnormality_patterns') or [
        r'(?:嗜酸性粒细胞|嗜碱性粒细胞|中性粒细胞|淋巴细胞|单核细胞|白细胞|红细胞|血红蛋白|血小板|'
        r'转氨酶|丙氨酸氨基转移酶|天门冬氨酸氨基转移酶|氨基转移酶|胆红素|肌酐|尿素氮|尿素|尿酸|'
        r'血糖|血钾|血钠|血钙|C反应蛋白|降钙素原|尿蛋白|尿白细胞|尿红细胞|尿潜血|尿糖|尿酮体)'
        r'.{0,8}(?:计数|百分比|比值|水平|浓度)?(?:升高|降低|偏高|偏低|异常|阳性)'
    ]
    return any(re.search(pat, name, re.IGNORECASE) for pat in patterns)


def is_routine_supplement(drug_name):
    """Identify routine infant nutritional/vitamin supplements (e.g. 维生素AD滴剂, 伊可新, 钙剂, DHA)."""
    text = (drug_name or '').strip()
    if not text:
        return False
    kb = load_clinical_kb()
    pat = kb.get('routine_supplements_regex') or (
        r'维生素\s*(?:AD|D|D3|A|C|B\d*)|伊可新|鱼肝油|碳酸钙|葡萄糖酸钙|乳酸钙|醋酸钙|螯合钙|DHA|钙铁锌'
    )
    return bool(re.search(pat, text, re.IGNORECASE))


def classify_dosage_form(drug_name):
    """Classify medication dosage form with inhalation taking strict precedence over oral/liquid."""
    name = (drug_name or '').strip()
    tax = (load_clinical_kb().get('dosage_form_taxonomy') or {})
    inhal_re = re.compile(tax.get('inhalation_form_regex') or r'吸入用|雾化吸入|雾化液|吸入剂|气雾剂')
    liquid_re = re.compile(tax.get('liquid_form_regex') or r'(?<!干)混悬液|口服液|糖浆|滴剂|喷雾剂|溶液|合剂|乳剂|滴鼻液|滴眼液')
    oral_re = re.compile(tax.get('oral_form_regex') or r'干混悬剂|(?<!干)混悬液|口服液|糖浆|胶囊|颗粒|咀嚼片|泡腾片|含片|滴丸|片|丸|散')
    topical_re = re.compile(tax.get('topical_form_regex') or r'脐贴|贴剂|贴|软膏|乳膏|凝胶|搽剂|洗剂|外用溶液|膏药|膏')
    inject_re = re.compile(tax.get('inject_form_regex') or r'注射液|注射用|粉针')
    oral_inj_re = re.compile(tax.get('oral_capable_injectables_regex') or r'氯化钾注射液|硫酸镁注射液|维生素[kK]1注射液')

    is_inhalation = bool(inhal_re.search(name))
    is_inject = bool(inject_re.search(name)) and not is_inhalation
    is_topical = bool(topical_re.search(name)) and not is_inhalation and not is_inject
    is_liquid = bool(liquid_re.search(name)) and not is_inhalation and not is_inject and not is_topical
    is_oral = bool(oral_re.search(name)) and not is_inhalation and not is_topical and not is_inject
    is_oral_capable_inject = bool(oral_inj_re.search(name))

    if is_inhalation:
        category = 'inhalation'
    elif is_inject:
        category = 'injectable'
    elif is_topical:
        category = 'topical'
    elif is_oral or is_liquid:
        category = 'oral'
    else:
        category = 'other'

    return {
        'category': category,
        'is_inhalation': is_inhalation,
        'is_liquid': is_liquid,
        'is_oral': is_oral,
        'is_topical': is_topical,
        'is_inject': is_inject,
        'is_oral_capable_injectable': is_oral_capable_inject,
    }


def evaluate_route_compatibility(drug_name, route, route_detail='', note=''):
    """Evaluate dosage form vs route compatibility, penetrating '其他' explanations and honoring clinical practice."""
    name = (drug_name or '').strip()
    route_clean = (route or '').strip()
    detail_clean = (route_detail or '').strip()
    note_clean = (note or '').strip()
    if not name or not route_clean:
        return 'unknown', {}

    tax = (load_clinical_kb().get('dosage_form_taxonomy') or {})
    form = classify_dosage_form(name)
    route_combined = ' '.join(x for x in (route_clean, detail_clean) if x)

    # Check if '其他' route is completely unexplained
    if '其他' in label(route_clean) and not detail_clean and not note_clean:
        return 'other_route_unexplained', {'name': name, 'route': route_clean}

    if form['is_inhalation']:
        inhal_ok = re.compile(tax.get('inhalation_compatible_route_regex') or r'雾化|吸入|喷')
        if inhal_ok.search(route_combined):
            return 'compatible', {}
        if re.search(r'口服|静脉|肌注|肌内|皮下|外用', route_combined):
            return 'dosage_form_route_conflict', {'name': name, 'route': route_clean, 'route_detail': detail_clean}
        return 'compatible', {}

    if form['is_inject']:
        if form['is_oral_capable_injectable'] and '口服' in route_combined:
            return 'compatible_oral_injectable', {'name': name, 'route': route_clean, 'clinical_note': '儿科临床常规可稀释口服注射液'}
        inj_other_ok = re.compile(tax.get('inject_compatible_other_route_regex') or r'微量泵入|微泵|泵入|静推|静滴|静脉|肌注|肌肉|皮下|皮内|雾化|吸入')
        if inj_other_ok.search(route_combined) or inj_other_ok.search(note_clean):
            return 'compatible', {}
        non_inj_re = re.compile(tax.get('non_inject_route_regex') or r'口服|外用|外敷|涂抹|灌肠|推拿')
        if non_inj_re.search(route_combined):
            return 'dosage_form_route_conflict', {'name': name, 'route': route_clean, 'route_detail': detail_clean}
        return 'compatible', {}

    if form['is_topical']:
        non_top_re = re.compile(tax.get('non_topical_route_regex') or r'口服|含服|吞服|注射|肌注|静滴|静脉|雾化')
        if non_top_re.search(route_combined):
            return 'dosage_form_route_conflict', {'name': name, 'route': route_clean, 'route_detail': detail_clean}
        return 'compatible', {}

    if form['is_oral']:
        non_oral_re = re.compile(tax.get('non_oral_route_regex') or r'外用|外敷|外涂|涂抹|注射|肌注|肌肉|静滴|静脉|皮下|皮内|滴眼|滴鼻|雾化')
        if non_oral_re.search(route_combined):
            return 'dosage_form_route_conflict', {'name': name, 'route': route_clean, 'route_detail': detail_clean}
        return 'compatible', {}

    return 'compatible', {}


def _to_mg(val, nunit):
    if val is None:
        return None
    if nunit == 'g':
        return val * 1000.0
    if nunit == 'mg':
        return val
    if nunit == 'ug':
        return val / 1000.0
    if nunit == 'kg':
        return val * 1000000.0
    return None


def evaluate_liquid_mass_unit(drug_name, val, raw_unit, nunit):
    """Distinguish valid active-ingredient mass prescriptions (e.g. 氯化钾口服溶液 1g, 布洛芬混悬液 0.08g) from true unit/dose errors (e.g. 布洛芬混悬液 0.5g)."""
    name = (drug_name or '').strip()
    if not name or nunit not in ('g', 'mg', 'kg', 'ug'):
        return 'not_applicable', {}
    form = classify_dosage_form(name)
    if form['is_inhalation'] or not form['is_liquid']:
        return 'not_applicable', {}

    tax = (load_clinical_kb().get('dosage_form_taxonomy') or {})
    mass_ok_re = re.compile(tax.get('mass_unit_valid_liquids_regex') or r'氯化钾口服溶液|乳果糖口服溶液')
    if mass_ok_re.search(name):
        return 'valid_active_mass', {'name': name, 'dose': f'{val:g}{raw_unit}' if val is not None else raw_unit, 'reason': '常规按有效成分质量开方的口服溶液'}

    ceilings = tax.get('liquid_active_mass_safe_ceilings_mg') or {
        '布洛芬混悬液': 200.0,
        '布洛芬混悬滴剂': 100.0,
        '对乙酰氨基酚混悬滴剂': 200.0,
    }
    val_mg = _to_mg(val, nunit)
    for key, ceiling_mg in ceilings.items():
        if key in name and val_mg is not None:
            if 0 < val_mg <= float(ceiling_mg):
                return 'valid_active_mass', {
                    'name': name, 'dose': f'{val:g}{raw_unit}', 'val_mg': val_mg,
                    'ceiling_mg': float(ceiling_mg), 'reason': '按有效成分质量换算在儿科常规单次剂量范围内',
                }
            return 'liquid_form_mass_unit', {
                'name': name, 'dose': f'{val:g}{raw_unit}', 'unit': raw_unit,
                'val_mg': val_mg, 'ceiling_mg': float(ceiling_mg),
                'reason': '口服液体制剂使用质量单位且超出儿科单次常规有效成分上限',
            }

    return 'liquid_form_mass_unit', {'name': name, 'dose': f'{val:g}{raw_unit}' if val is not None else raw_unit, 'unit': raw_unit}


def parse_grade_number(grade_text):
    m = re.search(r'([1-4])\s*级', str(grade_text or ''))
    return int(m.group(1)) if m else None


def evaluate_ae_grade_support(record, grade_facts_dict, subject_aes):
    """Determine if objective numeric fields or concurrent hospitalized/grade-3 AEs directly support the recorded grade."""
    f = record['fields']
    gnum = parse_grade_number(f.get('严重程度', ''))
    start, end = day(f.get('开始日期', '')), day(f.get('结束日期', ''))
    duration_days = (end - start).days if start and end and end >= start else None
    tx = label(f.get('治疗情况', ''))
    is_hospitalized = '住院' in tx

    name = grade_facts_dict.get('event', '')
    numeric_supports = False
    summary = ''

    if name in ('发热', '发热（腋温）'):
        tc = grade_facts_dict.get('temperature_grade_candidates') or []
        temp = grade_facts_dict.get('temperature')
        if gnum in (1, 2) and tc == [gnum]:
            numeric_supports = True
            summary = f'最高体温{temp}℃，符合{gnum}级标准'
        elif gnum == 3 and 3 in tc and (duration_days is None or duration_days < 4):
            numeric_supports = True
            summary = f'最高体温{temp}℃（病程{(duration_days or 0) + 1}天<5天），符合3级标准(≥39.5℃)'
    elif name in ('硬结', '肿胀', '红晕'):
        dg = grade_facts_dict.get('diameter_only_grade')
        diam = grade_facts_dict.get('diameter_cm')
        if gnum in (1, 2, 3) and dg == gnum:
            numeric_supports = True
            summary = f'最大直径{diam}cm，符合{gnum}级标准'
    elif name in ('腹泻', '呕吐'):
        fg = grade_facts_dict.get('frequency_component_grade')
        freq = grade_facts_dict.get('recorded_frequency_per_day')
        if gnum in (1, 2, 3) and fg == gnum:
            numeric_supports = True
            summary = f'发生频率{freq:g}次/天，符合{gnum}级标准'

    concurrent_support = []
    for other in subject_aes or []:
        if other['rid'] == record['rid']:
            continue
        of = other['fields']
        og = parse_grade_number(of.get('严重程度', ''))
        os_d, oe_d = day(of.get('开始日期', '')), day(of.get('结束日期', ''))
        overlap = bool(start and os_d and start <= (oe_d or os_d) and os_d <= (end or start))
        if overlap and gnum and og and og >= gnum:
            concurrent_support.append({
                'rid': other['rid'],
                'name': event_name(other),
                'grade': of.get('严重程度', ''),
                'start': of.get('开始日期', ''),
                'frequency': of.get('发生频率（次/天）', ''),
                'temperature': of.get('最高体温（℃）', ''),
            })

    if not summary:
        if is_hospitalized and gnum == 3:
            summary = '住院治疗支持3级'
        elif concurrent_support:
            c_names = '、'.join(f'{c["name"]}({c["grade"]})' for c in concurrent_support[:2])
            summary = f'同期伴随同级事件：{c_names}'

    return {
        'duration_days': duration_days,
        'is_hospitalized': is_hospitalized,
        'numeric_supports_grade': numeric_supports,
        'grade_evidence_summary': summary,
        'concurrent_same_or_higher_grade_aes': concurrent_support,
    }
