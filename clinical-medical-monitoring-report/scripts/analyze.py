"""Current-project, read-only medical monitoring analysis. Python >=3.10, openpyxl."""
import argparse
import csv
import hashlib
import json
import re
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from xml.sax.saxutils import escape

VERSION = '2026-11-23.1'
FILES = {'registry': 'ctms_yl_dengji.xlsx', 'enrollment': 'ctms_yl_ruzuxinxi.xlsx',
         'consent': 'ctms_yl_zhiqing.xlsx', 'vaccination': 'ctms_yl_jiezhong.xlsx',
         'dropout': 'ctms_yl_beizhu (2).xlsx', 'ae': 'ctms_yl_buliang.xlsx', 'sae': 'ctms_yl_sae2.xlsx'}
FIELDS = {
    'registry': ['研究现场', '登记号', '试验部分', '分组名称'],
    'enrollment': ['研究现场', '登记号', '筛选号', '研究号', '分组'],
    'consent': ['研究现场', '登记号', '筛选号', '研究号', '分组'],
    'vaccination': ['现场', '登记号', '筛选号', '研究号', '分组', '剂次', '是否完成接种', '接种时间'],
    'dropout': ['现场', '登记号', '研究号', '分组', '脱落/备注类型', '备注说明', '死亡日期'],
    'ae': ['研究现场', '登记号', '研究号', '分组', 'id', '不良事件的ID', '发生剂次',
           '不良事件类型', '症状类型', '征集性症状/体征', '非征集性不良事件/SAE/AESI名称',
           '是否发生在接种后30分钟内', '严重程度', '相关性', '开始日期', '结束日期', '转归',
           '是否为严重不良事件（SAE）', 'SAE分类', '死亡日期', '是否为特殊关注的不良事件（AESI）', 'AESI分类'],
    'sae': ['研究现场', '登记号', '研究号', '分组', 'sameId', '报告类型', '报告时间', '创建时间',
            '发生剂次', '接种日期', 'SAE的医学术语（诊断）', '严重程度', 'SAE分类', '死亡日期',
            'SAE发生时间', 'SAE结束日期', '转归', '相关性']}
RELATED = {'可能有关', '很可能有关', '肯定有关'}
UNRELATED = {'无关', '可能无关', '肯定无关'}


def s(value):
    if value is None:
        return ''
    if isinstance(value, (datetime, date)):
        return value.isoformat(sep=' ') if isinstance(value, datetime) else value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def relation(value):
    value = re.sub(r'^\d+[.．、]\s*', '', value)
    return True if value in RELATED else False if value in UNRELATED else None


def timestamp(value):
    try:
        return datetime.fromisoformat(value.replace('/', '-'))
    except (ValueError, TypeError):
        return None


def category(r):
    if r['不良事件类型'] == '非征集性不良事件':
        return '非征集性'
    if r['不良事件类型'] == '征集性不良事件':
        return {'接种部位（局部）症状/体征': '征集性局部',
                '非接种部位（全身）症状/体征': '征集性全身'}.get(r['症状类型'], '')
    return ''


def load(data, include_legacy_sae=True):
    import openpyxl
    tables, manifest = {}, []
    for kind, name in FILES.items():
        if kind == 'sae' and not include_legacy_sae:
            tables[kind] = []
            continue
        path = data / name
        book = openpyxl.load_workbook(path, read_only=True, data_only=False)
        sheetname = name.split(' (')[0].replace('.xlsx', '')
        if sheetname not in book.sheetnames:
            raise ValueError(f'{name}: 找不到工作表 {sheetname}')
        sheet = book[sheetname]
        # Exporters may declare an incomplete used range; scan actual XML cells.
        sheet.reset_dimensions()
        rows = iter(sheet.iter_rows())
        next(rows)
        headers = [s(c.value) for c in next(rows)]
        for field in FIELDS[kind]:
            if headers.count(field) != 1:
                raise ValueError(f'{name}: 缺少或重复列 {field}')
        records = []
        for index, cells in enumerate(rows, 3):
            selected = {f: cells[headers.index(f)] for f in FIELDS[kind]}
            # Formatting and serial-number-only tail rows are not business records.
            if not any(s(c.value) for c in selected.values()):
                continue
            for f, c in selected.items():
                if c.data_type == 'f':
                    raise ValueError(f'{name}:{index} {f}: 业务字段含公式，需值导出')
                if f in {'id', 'sameId', '研究号', '登记号', '筛选号'} and c.data_type == 'n' and len(s(c.value)) > 15:
                    raise ValueError(f'{name}:{index} {f}: 长编号以数值保存，精度待核对')
            r = {f: s(c.value) for f, c in selected.items()}
            r['_source'] = f'{name}|{sheetname}|{index}'
            records.append(r)
        book.close()
        tables[kind] = records
        manifest.append({'kind': kind, 'file': name, 'sha256': sha(path), 'sheet': sheetname, 'records': len(records)})
    return tables, manifest


def subject(r):
    return (r.get('研究现场', r.get('现场', '')), r.get('研究号', ''))


def valid_dose(value):
    # Explicit positive numeric dose labels only; never infer booster labels.
    return isinstance(value, str) and re.fullmatch(r'[1-9][0-9]*', value) is not None


def unique_events(rows, key):
    grouped = defaultdict(list)
    for r in rows:
        if not r[key]:
            raise ValueError(f'{r["_source"]}: 缺少事件键 {key}')
        grouped[r[key]].append(r)
    result = []
    for identifier, group in sorted(grouped.items()):
        content = [{k: v for k, v in r.items() if not k.startswith('_')} for r in group]
        if any(c != content[0] for c in content[1:]):
            raise ValueError(f'{key}={identifier}: 同一技术标识内容冲突；先提供人工更正后的导出')
        result.append(dict(group[0], _sources=[r['_source'] for r in group]))
    return result


def latest_sae(rows):
    groups, selected, unresolved = defaultdict(list), [], []
    for r in rows:
        if not r['sameId']:
            raise ValueError(f'{r["_source"]}: 缺少sameId')
        groups[r['sameId']].append(r)
    for identifier, reports in sorted(groups.items()):
        if len({subject(r) for r in reports}) != 1:
            raise ValueError(f'SAE {identifier}: 同一sameId身份冲突')
        dates = [timestamp(r['报告时间']) for r in reports]
        reason = ''
        candidates = []
        if any(d is None for d in dates):
            reason = '报告时间缺失或不可解析'
        else:
            candidates = [r for r, d in zip(reports, dates) if d == max(dates)]
            if len(candidates) > 1:
                times = [timestamp(r['创建时间']) for r in candidates]
                if any(t is None for t in times):
                    reason = '报告时间并列，创建时间不可用'
                else:
                    candidates = [r for r, t in zip(candidates, times) if t == max(times)]
            if not reason and len(candidates) > 1:
                content = [{k: v for k, v in r.items() if not k.startswith('_')} for r in candidates]
                if any(c != content[0] for c in content[1:]):
                    reason = '报告时间和创建时间均并列且内容冲突'
        if reason:
            unresolved.append({'sameId': identifier, 'reason': reason, 'sources': [r['_source'] for r in reports]})
        else:
            selected.append(dict(candidates[0], _sources=[r['_source'] for r in reports]))
    return selected, unresolved


def metric(events, denominator, blocked=False):
    people = {subject(r) for r in events}
    valid_identity = all(all(p) for p in people)
    outside = people - denominator
    valid = valid_identity and not outside and not blocked
    n, N = len(people) if valid_identity else None, len(denominator)
    rate = n / N if valid and N else None
    return {'events': len(events), 'n': n, 'N': N, 'rate': rate,
            'display': f'{rate:.1%}（{n}/{N}）' if rate is not None else '',
            'status': 'verified' if valid else 'review',
            'outside_denominator': sorted(outside),
            'numerator': sorted(people), 'denominator': sorted(denominator),
            'event_sources': [r.get('_sources', [r['_source']]) for r in events]}


def analyze(tables, names, plans):
    issues = []

    def issue(code, sources, detail):
        issues.append({'code': code, 'sources': sorted(sources), 'detail': detail})

    registry = defaultdict(set)
    for r in tables['registry']:
        registry[(r['研究现场'], r['登记号'])].add(r['试验部分'])
    enroll = defaultdict(list)
    for r in tables['enrollment']:
        if not r['研究号']:
            continue
        enroll[subject(r)].append(r)
    identities = {}
    aliases = {}
    reverse_aliases = defaultdict(set)
    for key, rows in sorted(enroll.items()):
        groups = {r['分组'] for r in rows}
        parts = set().union(*(registry.get((key[0], r['登记号']), {''}) for r in rows))
        aliases[key] = {field: {r.get(field, '') for r in rows if r.get(field)} for field in ['登记号','筛选号']}
        for field, values in aliases[key].items():
            for value in values:
                reverse_aliases[(key[0], field, value)].add(key)
        if not all(key) or len(groups) != 1 or '' in groups or len(parts) != 1 or '' in parts or any(len(v)>1 for v in aliases[key].values()):
            issue('identity', [r['_source'] for r in rows], '身份/组别/研究部分不唯一或缺失')
            continue
        identities[key] = {'site': key[0], 'part': next(iter(parts)), 'group': next(iter(groups))}

    for alias, people in reverse_aliases.items():
        if len(people) > 1:
            issue('identity', [r['_source'] for p in people for r in enroll[p]], '同现场登记号或筛选号对应多个研究号')

    for kind in ['ae', 'vaccination', 'sae', 'dropout']:
        for r in tables[kind]:
            info = identities.get(subject(r))
            if info is None or (r['分组'] and r['分组'] != info['group']):
                issue('identity', [r['_source']], '无法唯一关联入组身份，或原组别不一致')
            for field, values in aliases.get(subject(r), {}).items():
                if r.get(field) and values and r[field] not in values:
                    issue('identity', [r['_source']], f'{field}与入组身份关系不一致')

    vaccine_rows = [r for r in tables['vaccination'] if r['是否完成接种'] == '是']
    vaccines = defaultdict(list)
    for r in vaccine_rows:
        if not all(subject(r)) or not valid_dose(r['剂次']):
            issue('vaccination', [r['_source']], '完成接种但身份/剂次缺失或无法识别')
        vaccines[(*subject(r), r['剂次'])].append(r)
    ae = unique_events(tables['ae'], 'id')
    for r in ae:
        r['_related'] = relation(r['相关性'])
        r['_category'] = category(r)
        raw = [r[f] for f in ['征集性症状/体征', '非征集性不良事件/SAE/AESI名称'] if r[f]]
        term = names.get(raw[0], {}) if len(raw) == 1 else {}
        r['_name'] = term.get('name', '')
        r['_chart_category'] = term.get('chart_category')
        for condition, code, detail in [
            (r['_related'] is None, 'relation', '相关性未识别，不能作为无关'),
            (not r['_category'], 'category', '事件分类缺失或未识别'),
            (not r['_name'], 'name', '名称缺失、冲突或无固定映射'),
            (r['严重程度'] not in {'1级', '2级', '3级', '4级', '5级'}, 'grade', '分级未识别'),
            (not valid_dose(r['发生剂次']), 'dose', '事件剂次缺失或未识别'),
            (r['是否为特殊关注的不良事件（AESI）'] not in {'是', '否'}, 'aesi', 'AESI标记缺失或未识别')]:
            if condition:
                issue(code, r['_sources'], detail)
    sae, sae_unresolved = latest_sae(tables['sae'])
    for item in sae_unresolved:
        issue('sae_latest', item['sources'], item['reason'])
    for r in sae:
        if any(x in r['报告类型'] for x in ['取消', '非SAE', '更正']):
            issue('sae_cancel', r['_sources'], '报告可能取消或更正，需人工确认事件有效性')
        matched = vaccines.get((*subject(r), r['发生剂次']), [])
        dates = {v['接种时间'] for v in matched}
        dayset = {timestamp(d).date() for d in dates if timestamp(d)}
        confirmed = len(dayset) == 1 and all(timestamp(d) for d in dates)
        r['_vaccination_date'] = next(iter(dayset)).isoformat() if confirmed else ''
        start = timestamp(r['SAE发生时间'])
        r['_days'] = (start.date() - next(iter(dayset))).days if confirmed and start else None
        source_date = timestamp(r['接种日期'])
        if source_date and confirmed and source_date.date() != next(iter(dayset)):
            issue('sae_vaccine_date', r['_sources'], 'SAE接种日期与接种表不一致')
            r['_days'], r['_vaccination_date'] = None, ''
        if not confirmed:
            issue('sae_vaccine_date', r['_sources'], '接种日期缺失、冲突或未关联；不影响已完成接种人数')
        if r['_days'] is not None and r['_days'] < 0:
            issue('sae_interval', r['_sources'], 'SAE发生早于对应接种日期，间隔待核对')
            r['_days'] = None

    # Scopes are built from actual enrollment groups, never historical group labels.
    scopes = {('全部', '', '', ''): set(enroll)}
    for key, info in identities.items():
        for label, site, part, group in [('研究部分', '', info['part'], ''),
                ('现场', info['site'], '', ''), ('组别', '', info['part'], info['group']),
                ('现场组别', info['site'], info['part'], info['group'])]:
            scopes.setdefault((label, site, part, group), set()).add(key)
    all_vaccinated = {k[:2] for k in vaccines if all(k[:2])}
    doses = sorted({r['剂次'] for r in vaccine_rows if valid_dose(r['剂次'])}, key=int)
    results, evidence = [], {}
    identity_bad = any(i['code'] in {'identity', 'vaccination'} for i in issues)
    name_values = sorted({r['_name'] for r in ae if r['_name']})
    for scope, members in sorted(scopes.items()):
        for dose in ['累计'] + doses:
            denominator = all_vaccinated if dose == '累计' else {k[:2] for k in vaccines if k[2] == dose and all(k[:2])}
            denominator = denominator if scope[0] == '全部' else denominator & members
            population = ae if scope[0] == '全部' else [r for r in ae if subject(r) in members]
            dose_missing = any(r['发生剂次'] not in doses for r in population)
            events = [r for r in population if dose == '累计' or r['发生剂次'] == dose]
            for kind in ['AE', 'AR', '≥3级AE', 'AESI']:
                base = [r for r in events if kind == 'AE' or
                        (kind == 'AR' and r['_related'] is True) or
                        (kind == '≥3级AE' and r['严重程度'] in {'3级','4级','5级'}) or
                        (kind == 'AESI' and r['是否为特殊关注的不良事件（AESI）'] == '是')]
                blocked = identity_bad or (dose != '累计' and dose_missing)
                blocked |= kind == 'AR' and any(r['_related'] is None for r in events)
                blocked |= kind == '≥3级AE' and any(r['严重程度'] not in {'1级', '2级', '3级', '4级', '5级'} for r in events)
                blocked |= kind == 'AESI' and any(r['是否为特殊关注的不良事件（AESI）'] not in {'是', '否'} for r in events)
                slices = [('总体', '', base)]
                if kind in {'AE', 'AR'}:
                    slices += [(c, '', [r for r in base if r['_category'] == c]) for c in ['征集性局部', '征集性全身', '非征集性']]
                    slices += [('症状', name, [r for r in base if r['_name'] == name]) for name in name_values]
                for classification, name, subset in slices:
                    bad = blocked or (classification == '症状' and any(not r['_name'] for r in base))
                    bad |= classification in {'征集性局部', '征集性全身', '非征集性'} and any(not r['_category'] for r in base)
                    m = metric(subset, denominator, bad)
                    identifier = f'M{len(results)+1:06d}'
                    evidence[identifier] = m
                    results.append(dict(id=identifier, scope=scope[0], site=scope[1], part=scope[2], group=scope[3],
                                        dose=dose, kind=kind, category=classification, name=name,
                                        **{k: m[k] for k in ['events', 'n', 'N', 'rate', 'display', 'status']}))
        # SAE total is independent of AE; latest-row conflicts block descriptive finalization.
        subset = sae if scope[0] == '全部' else [r for r in sae if subject(r) in members]
        den = all_vaccinated if scope[0] == '全部' else all_vaccinated & members
        m = metric(subset, den, identity_bad or bool(sae_unresolved) or any(i['code'] == 'sae_cancel' for i in issues))
        identifier = f'M{len(results)+1:06d}'
        evidence[identifier] = m
        results.append(dict(id=identifier, scope=scope[0], site=scope[1], part=scope[2], group=scope[3], dose='累计',
                            kind='SAE', category='总体', name='', **{k: m[k] for k in ['events', 'n', 'N', 'rate', 'display', 'status']}))

    progress = []
    for scope, members in sorted(scopes.items()):
        if scope[0] != '现场组别':
            continue
        progress.append({'site': scope[1], 'part': scope[2], 'group': scope[3], 'enrolled': len(members),
                         'vaccinated': {d: len({k[:2] for k in vaccines if k[2] == d} & members) for d in doses},
                         'dropout': len({subject(r) for r in tables['dropout'] if '脱落' in r['脱落/备注类型']} & members)})
    # Plan scope is explicit; age strata mappings must be supplied, never inferred from current age.
    plan_results = []
    used = set()
    for p in plans:
        required = {'site', 'part', 'age', 'groups', 'planned'}
        if not required <= p.keys() or not isinstance(p['planned'], int) or isinstance(p['planned'], bool) or p['planned'] <= 0:
            raise ValueError('入组计划需site/part/age/groups及正整数planned')
        members = set()
        for group in p['groups']:
            key = (p['site'], p['part'], group)
            if key in used:
                raise ValueError('计划范围重叠')
            used.add(key)
            matching = scopes.get(('现场组别', *key))
            if matching is None:
                raise ValueError(f'计划中组别不在实际数据中: {key}')
            members |= matching
        actual = len(members)
        plan_results.append(dict(p, actual=actual, remaining=max(p['planned']-actual, 0), rate=actual/p['planned']))
    deaths = defaultdict(list)
    for kind, rows in [('ae', ae), ('sae', sae), ('dropout', tables['dropout'])]:
        for r in rows:
            if r.get('死亡日期') or '死亡' in r.get('转归', '') or (kind == 'dropout' and '死亡' in r['备注说明']):
                deaths[subject(r)].append({'source': r['_source'], 'date': r.get('死亡日期', ''), 'kind': kind})
    flagged = {subject(r) for r in ae if r['是否为严重不良事件（SAE）'] == '是'}
    independent = {subject(r) for r in sae}
    reconciliation = {'ae_flagged_people': sorted(flagged), 'sae_people': sorted(independent),
                      'ae_only': sorted(flagged-independent), 'sae_only': sorted(independent-flagged),
                      'note': '仅按受试者初筛差异；事件级对应必须人工核对，不宣称已完成SAE一致性核查。'}
    screening = {(r['研究现场'], r['筛选号']) for r in tables['consent'] if r['筛选号']}
    summary = {'screened': len(screening), 'enrolled': len(enroll), 'vaccinated_people': len(all_vaccinated),
               'vaccinated_subject_doses': len(vaccines), 'ae_events': len(ae),
               'sae_events_with_resolved_latest': len(sae), 'sae_unresolved': len(sae_unresolved)}
    return {'version': VERSION, 'summary': summary, 'metrics': results, 'progress': progress, 'plans': plan_results,
            'ae_events': ae, 'sae_events': sae, 'sae_history': tables['sae'], 'issues': issues,
            'evidence': evidence, 'identities': [{'subject': k, **v} for k, v in sorted(identities.items())],
            'source_records': tables,
            'thirty_minutes': [r for r in ae if r['是否发生在接种后30分钟内'] == '是'],
            'death_candidates': [{'subject': k, 'evidence': v} for k, v in sorted(deaths.items())],
            'sae_reconciliation': reconciliation,
            'release': 'draft_requires_independent_review'}


def chart(path, title, rows):
    """SVG bars keep exact values in visible labels; no unverified rates or inferred zeroes."""
    if not rows:
        return
    width, top, step, left, chartwidth = 1550, 90, 62, 820, 550
    height = top + step * len(rows) + 60
    percentage = '报告率' in title
    maximum = 1 if percentage else (max(v for _, v, _ in rows) or 1)
    elements = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
                '<rect width="100%" height="100%" fill="white"/>',
                '<g font-family="Microsoft YaHei, Noto Sans CJK SC, sans-serif" fill="#183247">',
                f'<text x="30" y="40" font-size="24">{escape(title)}</text>']
    for fraction in [.25, .5, .75, 1]:
        x = left + chartwidth*fraction
        label = f'{fraction:.0%}' if percentage else f'{maximum*fraction:g}'
        elements += [f'<line x1="{x}" y1="75" x2="{x}" y2="{height-35}" stroke="#e4ebef"/>',
                     f'<text x="{x}" y="{height-10}" font-size="14">{label}</text>']
    for i, (label, value, suffix) in enumerate(rows):
        y = top + step*i
        elements += [f'<text x="30" y="{y+22}" font-size="15">{escape(label)}</text>',
                     f'<rect x="{left}" y="{y}" width="{value/maximum*chartwidth:.3f}" height="32" fill="#257c9c"/>',
                     f'<text x="{left+value/maximum*chartwidth+10:.3f}" y="{y+22}" font-size="15">{escape(suffix)}</text>']
    elements += [f'<line x1="{left}" y1="70" x2="{left}" y2="{height-35}" stroke="#8296a1"/>',
                 f'<text x="{left}" y="{height-10}" font-size="14">0</text>', '</g></svg>']
    path.write_text('\n'.join(elements), encoding='utf-8')


def export(result, out, questions):
    dump(out/'audit.json', result)
    public = [{k: v for k, v in r.items()} for r in result['metrics'] if r['status'] == 'verified']
    progress_ok = not any(i['code'] in {'identity','vaccination'} for i in result['issues'])
    dump(out/'verified-statistics.json', {'metrics': public, 'progress': result['progress'] if progress_ok else [],
                                        'plans': result['plans'] if progress_ok else [], 'release': result['release']})
    event_tables = {}
    for label, events in [('sae-list', result['sae_events']),
                          ('aesi-list', [r for r in result['ae_events'] if r['是否为特殊关注的不良事件（AESI）']=='是']),
                          ('grade3-list', [r for r in result['ae_events'] if r['严重程度']=='3级'])]:
        event_tables[label] = [{k: v for k,v in r.items() if not k.startswith('_') or k in {'_name','_source','_vaccination_date','_days'}} for r in events]
    grade_distribution = []
    for r in result['metrics']:
        if r['kind'] not in {'AE','AR'} or r['category'] != '症状':
            continue
        sources = {x for group in result['evidence'][r['id']]['event_sources'] for x in group}
        for grade in ['1级','2级','3级','4级','5级']:
            subset = [e for e in result['ae_events'] if e['_source'] in sources and e['严重程度']==grade]
            grade_distribution.append({'metric_id': r['id'], 'grade': grade, 'events': len(subset),
                                       'people': len({subject(e) for e in subset})})
    for name, rows in [('statistics', result['metrics']), ('progress', result['progress']),
                       ('symptom-grades', grade_distribution), *event_tables.items()]:
        if rows:
            with (out/f'{name}.csv').open('w', encoding='utf-8-sig', newline='') as f:
                writer = csv.DictWriter(f, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
    lines = ['# 已核验计算结果（草稿写作输入）', '', '尚需独立人工核验；不得将脚本完成等同报告验收。', '',
             '|指标ID|范围|组别|剂次|指标|分类/症状|例次|人数|N|发生率|', '|---|---|---|---|---|---|---:|---:|---:|---|']
    for r in public:
        if r['scope'] in {'全部', '组别'} and r['category'] == '总体':
            lines.append('|'+ '|'.join(str(r[k]) for k in ['id','scope','group','dose','kind','category','events','n','N','display'])+'|')
    (out/'writing-input.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')
    # No rewrite, filtering, deduplication, or newline normalization of supplied descriptions.
    if questions is not None:
        if not isinstance(questions, list) or not all(isinstance(q, str) and q.strip() for q in questions):
            raise ValueError('问题输入必须是非空原文描述字符串数组')
        dump(out/'questions-copy.json', questions)
        (out/'questions.md').write_text('\n\n'.join(f'{i+1}. {q}' for i, q in enumerate(questions))+'\n', encoding='utf-8')
        assert json.loads((out/'questions-copy.json').read_text(encoding='utf-8')) == questions
    from report_tables import export_tables
    export_tables(result, out)
    chartdir = out/'charts'
    chartdir.mkdir()
    from sae_pie import export_sae_pie
    dump(chartdir/'index.json', export_sae_pie(result, out))
    dump(out/'review-status.json', {'release': result['release'], 'issues': result['issues'],
         'required_manual_reviews': ['名称映射', '独立重算与名单核对', 'SAE事件级来源核对', '死亡证据核对', '图表中文与正文可读性', '目标智能体文件/执行/图片写入能力'],
         'intentional_blank': ['暂停/提前终止'], 'not_generated': ['潜在安全性信号识别', '无正式编码的SOC图']})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--names', type=Path)
    parser.add_argument('--plans', type=Path)
    parser.add_argument('--questions', type=Path)
    parser.add_argument('--inspect', action='store_true')
    args = parser.parse_args()
    if args.out.exists():
        raise ValueError('输出目录已存在；请指定新的运行目录，避免覆盖既有核验结果')
    tables, manifest = load(args.data)
    args.out.mkdir(parents=True)
    dump(args.out/'manifest.json', {'version': VERSION, 'sources': manifest,
        'all_workbooks': [{'file': p.name, 'sha256': sha(p)} for p in sorted(args.data.glob('*.xlsx'))],
        'inputs': {k: sha(p) for k,p in [('names',args.names),('plans',args.plans),('questions',args.questions)] if p},
        'script_sha256': sha(Path(__file__))})
    if args.inspect:
        raw = sorted({r[f] for r in tables['ae'] for f in ['征集性症状/体征','非征集性不良事件/SAE/AESI名称'] if r[f]})
        dump(args.out/'names-to-map.json', {n: {'name': n, 'reason': '保留原始名称，待智能体逐条核对', 'review': 'pending'} for n in raw})
        dump(args.out/'groups.json', sorted({r['分组'] for r in tables['enrollment'] if r['研究号']}))
        return
    if args.names is None:
        raise ValueError('先--inspect，再提供逐条核对保存的--names映射')
    names = json.loads(args.names.read_text(encoding='utf-8-sig'))
    for raw, entry in names.items():
        if not isinstance(entry, dict) or not entry.get('name') or not entry.get('reason') or entry.get('review') not in {'agent-reviewed','monitor-approved'}:
            raise ValueError(f'名称映射尚未核对或缺少判定依据: {raw}')
    plans = json.loads(args.plans.read_text(encoding='utf-8-sig')) if args.plans else []
    questions = json.loads(args.questions.read_text(encoding='utf-8-sig')) if args.questions else None
    result = analyze(tables, names, plans)
    export(result, args.out, questions)
    print(json.dumps({'summary': result['summary'], 'issues': len(result['issues']), 'release': result['release']}, ensure_ascii=True))


if __name__ == '__main__':
    main()
