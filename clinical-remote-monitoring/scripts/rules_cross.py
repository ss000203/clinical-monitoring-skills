"""Rules 13-15 & 17-20 (Cross-table & Type-A Deterministic rules):
Includes lab-only AE filtering on Diary/Contact cards (Rule 19/20), dual-side dose anchoring on Contact cards (Rule 20), and untouched Rule 18 logic."""
import re

from clinical_tagger import is_lab_abnormality_ae
from ingest import day, event_name, label, number

CARD_CATEGORIES = (
    ('ae', '是否发生不良事件', '发生剂次', '发生阶段'),
    ('med', '是否使用合并用药', '剂次', '发生阶段'),
    ('cvac', '是否接种其他疫苗', '发生剂次', '阶段'),
)


def _fmt_dose(dose):
    if dose is None:
        return ''
    return str(int(dose)) if float(dose).is_integer() else str(dose)


def _format_concrete_items(records, max_items=3):
    shown = []
    for item in records[:max_items]:
        name = (item.get('name') or '').strip() or '未命名记录'
        date = (item.get('date') or '').strip()
        shown.append(f'“{name}”（{date}）' if date else f'“{name}”')
    text = '、'.join(shown)
    if len(records) > max_items:
        text += f'等{len(records)}条'
    return text


def card_event_summary(category, record):
    f = record['fields']
    if category == 'ae':
        return {
            'rid': record['rid'],
            'name': event_name(record),
            'date': f.get('开始日期', ''),
            'is_lab_abnormality': is_lab_abnormality_ae(record),
        }
    if category == 'med':
        return {'rid': record['rid'], 'name': f.get('药物通用名称', ''), 'date': f.get('开始日期', '')}
    return {'rid': record['rid'], 'name': f.get('疫苗名称', ''), 'date': f.get('接种日期', '')}


def record_phase(record, field):
    """Some exports repeat 阶段 for parent/detail records; use the detail value with a real time phase."""
    f = record['fields']
    phases = {'0-14天', '15-30天', '30天外'}
    if f.get(field) in phases:
        return f[field]
    for key, value in f.items():
        if key.startswith(field + '@') and value in phases:
            return value
    return f.get(field, '')


def card_mismatches(card, groups, phase, kind):
    """Compare card yes/no flags against target tables.
    v3.0: When card says '否' for AE, filter out pure laboratory test abnormalities (e.g. 嗜酸性粒细胞计数升高) that parents cannot observe at home."""
    dose = number(card['fields'].get('剂次'))
    flags, evidence, excluded_lab = {}, {}, []
    for category, flag_field, dose_field, phase_field in CARD_CATEGORIES:
        want = label(card['fields'].get(flag_field, ''))
        raw_records = [
            r for r in groups.get(category, [])
            if number(r['fields'].get(dose_field)) == dose and record_phase(r, phase_field) == phase
        ]
        if category == 'ae' and want == '否':
            clinical_records = []
            for r in raw_records:
                if is_lab_abnormality_ae(r):
                    excluded_lab.append(card_event_summary('ae', r))
                else:
                    clinical_records.append(r)
            records = clinical_records
        else:
            records = raw_records

        evidence[category] = [card_event_summary(category, r) for r in records]
        if want == '是' and not raw_records:
            flags[category] = kind + '_yes_table_empty_' + ('0_14d' if phase == '0-14天' else '15_30d')
        elif want == '否' and records:
            flags[category] = kind + '_no_table_has_records_' + ('0_14d' if phase == '0-14天' else '15_30d')
    card['_excluded_lab_only_aes'] = excluded_lab
    return flags, evidence


def build_card_drafts(subject, rule, dose, phase, card_stage_original, mismatches, evidence, issue_keys, catalog):
    """v3.0 Type-A Deterministic Drafts for Rules 19 & 20:
    Anchors dose explicitly on both source card and target table when contact card stage name does not state the dose."""
    card_table = '日记卡信息一览表' if rule == '19' else '联系卡信息一览表'
    phase_disp = '0—14天' if phase == '0-14天' else '15—30天'
    dose_str = _fmt_dose(dose)

    if rule == '20' and (card_stage_original or '').strip():
        orig = card_stage_original.strip()
        if dose_str and f'第{dose_str}剂' in orig:
            stage_txt = f'（{orig}）'
        elif dose_str:
            stage_txt = f'第{dose_str}剂（{orig}）'
        else:
            stage_txt = f'（{orig}）'
        target_dose_scope = f'第{dose_str}剂{phase_disp}' if dose_str else f'同剂次{phase_disp}'
    else:
        stage_txt = f'第{dose_str}剂（{phase_disp}）' if dose_str else f'（{phase_disp}）'
        target_dose_scope = f'同剂次{phase_disp}'

    cat_meta = {
        'ae': (
            f'{rule}_{"diary" if rule == "19" else "contact"}_ae_mismatch',
            '通用不良事件一览表', '发生不良事件', '未发生不良事件',
        ),
        'med': (
            f'{rule}_{"diary" if rule == "19" else "contact"}_med_mismatch',
            '合并用药一览表', '使用合并用药', '未使用合并用药',
        ),
        'cvac': (
            f'{rule}_{"diary" if rule == "19" else "contact"}_cvac_mismatch',
            '合并疫苗一览表', '接种其他疫苗', '未接种其他疫苗',
        ),
    }

    entries = (catalog or {}).get('entries', {})
    drafts = []
    for category, flag in mismatches.items():
        ckey, target_table, yes_phrase, no_phrase = cat_meta[category]
        entry = entries.get(ckey, {})
        cat_label = entry.get('label', f'{"日记卡" if rule == "19" else "联系卡"}与{category}不一致')
        if '_yes_table_empty_' in flag:
            desc = (
                f'{subject} {cat_label}：{card_table}{stage_txt}填“{yes_phrase}”，'
                f'但{target_table}{target_dose_scope}无记录。请核实对应记录是否漏录或卡片是否误填。'
            )
        else:
            recs = evidence.get(category) or []
            desc = ''
            for cap in (3, 2, 1):
                items_str = _format_concrete_items(recs, max_items=cap)
                candidate = (
                    f'{subject} {cat_label}：{card_table}{stage_txt}填“{no_phrase}”，'
                    f'但{target_table}{target_dose_scope}记录{items_str}。请核实卡片是否漏填或记录归属。'
                )
                if len(candidate) <= 150 or cap == 1:
                    desc = candidate
                    break
        drafts.append({
            'category': category,
            'catalog_key': ckey,
            'issue_key': issue_keys.get(category, f'{subject}|{rule}|{dose}|{category}'),
            'draft_description': desc,
            'default_severity': entry.get('default_severity', '轻微'),
            'default_clauses': entry.get('default_clauses', []),
        })
    return drafts


def build_fu_drafts(subject, record_rid, facts, catalog):
    """Rule 18 deterministic draft findings (kept 100% unchanged per user instruction)."""
    entries = (catalog or {}).get('entries', {})
    flags = facts.get('flags') or []
    node = (facts.get('node') or '').strip()
    mode = (facts.get('mode') or '').strip()
    call_time = (facts.get('call_time') or '').strip()
    target = (facts.get('target') or '').strip()
    drafts = []
    for fl in flags:
        if fl in ('face_with_call', 'face_with_call_no_site'):
            ckey = '18_fu_mode_conflict'
            entry = entries.get(ckey, {})
            desc = (
                f'{subject} {entry.get("label", "随访方式矛盾")}：随访信息统计“{node}”记录方式为“{mode}”，'
                f'但同条记录填有通话时间{call_time}。请核实该次随访实际方式。'
            )
            ikey = f'{subject}|18|{record_rid}' if fl == 'face_with_call' else f'{subject}|18|{record_rid}|no_site'
        elif fl == 'face_node_non_face_no_note':
            ckey = '18_fu_mode_change_unexplained'
            entry = entries.get(ckey, {})
            desc = (
                f'{subject} {entry.get("label", "面访变更未说明原因")}：随访信息统计“{node}”应为面访，'
                f'但实际方式记为“{mode}”且备注未说明原因。请核实变更原因。'
            )
            ikey = f'{subject}|18|{record_rid}|non_face'
        elif fl in ('phone_self_infant', 'face_only_self'):
            ckey = '18_fu_target_questionable'
            entry = entries.get(ckey, {})
            desc = (
                f'{subject} {entry.get("label", "随访对象疑问")}：随访信息统计“{node}”方式为“{mode}”，'
                f'但随访对象记为“{target}”。请核实实际随访对象及监护人参与情况。'
            )
            ikey = f'{subject}|18|{record_rid}|target'
        else:
            continue
        drafts.append({
            'flag': fl,
            'catalog_key': ckey,
            'issue_key': ikey,
            'draft_description': desc,
            'default_severity': entry.get('default_severity', '轻微'),
            'default_clauses': entry.get('default_clauses', []),
        })
    return drafts


def age_years(birth, on):
    if not birth or not on:
        return None
    return on.year - birth.year - ((on.month, on.day) < (birth.month, birth.day))


def icf_facts(r):
    f = r['fields']
    signer = f.get('签署人', '')
    tokens = re.findall(r'父亲|母亲|爸爸|妈妈|爷爷|奶奶|外公|外婆|祖父|祖母|本人|受试者|其他', signer)
    if re.search(r'父母|双亲', signer):
        tokens.extend(['父亲', '母亲'])
    has_self = any(t in ('本人', '受试者') for t in tokens)
    has_other = '其他' in tokens
    two_guardians = len(tokens) >= 2 and not has_self and not has_other
    one_guardian = len(tokens) == 1 and not has_self and not has_other
    self_plus_one = has_self and len(tokens) == 2 and not has_other
    birth, sign = day(f.get('出生日期', '')), day(f.get('知情同意书的签署时间', ''))
    age = age_years(birth, sign)
    flags = []
    if two_guardians:
        flags.append('two_guardians')
    if age is not None and age < 8 and not one_guardian and not has_other:
        flags.append('under8_signer_combination')
    if age is not None and age >= 8 and not self_plus_one and not has_other:
        flags.append('over8_signer_combination')
    if has_other and (not f.get('其他，请描述') or label(f.get('是否需要委托书', '')) != '是'):
        flags.append('other_signer_proxy_incomplete')
    if label(f.get('签署人是否有疑问', '')) == '是' and not f.get('疑问的内容'):
        flags.append('question_content_missing')
    answer = f.get('研究者的答复', '')
    absolute = bool(re.search(r'绝对安全|绝对没|不会有任何|完全没有|百分之百|100%|保证不会|肯定没有|无任何', answer))
    return {
        'signer': signer, 'signer_tokens': tokens, 'age_at_signing': age,
        'two_guardians_hit': two_guardians, 'flags': flags,
        'other_description': f.get('其他，请描述', ''), 'proxy_required': f.get('是否需要委托书', ''),
        'trustee_blank_is_not_an_issue': True,
        'question': f.get('疑问的内容', ''), 'answer': answer, 'absolute_answer_hit': absolute,
        'answer_semantic_review_required': bool(answer),
    }


def text_identity(r, kind, birth):
    f = r['fields']
    desc = f.get(kind, '')
    subject = r['subject'] or f.get('筛选号', '')
    others = [s for s in re.findall(r'\b[AB]\d{2,3}\b', desc) if s != subject]
    sex_hit = re.search(r'(?:^|[，,、\s])([男女])(?:[，,、\s]|性|婴|孩|童|儿)', desc)
    sex_row = f.get('性别', '')
    flags = []
    if others:
        flags.append('other_subject_in_text:' + '/'.join(others))
    if sex_hit and sex_row and sex_hit[1] != sex_row[:1]:
        flags.append('sex_mismatch:' + sex_hit[1] + 'vs' + sex_row)
    event_date = day(f.get('备注日期', '') or f.get('偏离发生日期', '') or f.get('违背发生日期', '') or f.get('入组日期', ''))
    calc_months = None
    if birth and event_date and event_date >= birth:
        calc_months = (event_date.year - birth.year) * 12 + event_date.month - birth.month - (1 if event_date.day < birth.day else 0)
    month_hit = re.search(r'(\d+)\s*(?:个)?月(?:龄)?', desc)
    day_hit = re.search(r'(\d+)\s*天(?:女|男|婴|龄)', desc)
    if month_hit and calc_months is not None and abs(int(month_hit[1]) - calc_months) > 1:
        flags.append(f'age_month_mismatch:text{month_hit[1]}_calc{calc_months}')
    if day_hit and birth and event_date and abs((event_date - birth).days - int(day_hit[1])) > 2:
        flags.append(f'age_day_mismatch:text{day_hit[1]}_calc{(event_date - birth).days}')
    age_hints = [x for x in flags if x.startswith('age_')]
    flags = [x for x in flags if not x.startswith('age_')]
    mentions = []
    cleaned_for_vac = re.sub(
        r'[（(](?:DTcP[^）)]*|Hib疫苗)[）)]|第[一二三四1234]剂(?:试验用?)?疫苗'
        r'|后续(?:疫苗)?(?:接种|无法接种)|试验用?(?:疫苗|药品)|疫苗临床(?:研究|试验)|禁止接种任何疫苗',
        '',
        desc,
    )
    if re.search(r'百白破|五联|脊灰|轮状|Hib|乙肝|麻腮风|流脑|肺炎疫苗|水痘|流感疫苗|同类疫苗|合并疫苗|其他疫苗', cleaned_for_vac):
        mentions.append('vaccine')
    if re.search(r'发热|腹泻|皮疹|红晕|红肿|肿胀|呕吐|咳嗽|流涕|硬结', desc):
        mentions.append('ae')
    if re.search(r'SAE|严重不良事件|住院', desc):
        mentions.append('sae')
    if re.search(r'用药|药物|口服|静滴|肌注|输液', desc):
        mentions.append('medication')
    return {
        'description': desc, 'flags': flags, 'age_review_hints': age_hints,
        'mentioned': mentions, 'event_date': event_date.isoformat() if event_date else '',
        'calculated_age_months': calc_months,
    }
