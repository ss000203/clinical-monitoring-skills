"""Reader-facing tables, separate from the complete audit exports."""
from pathlib import Path


def cell(value):
    return str(value if value is not None else '').replace('|', '\\|').replace('\n', '<br>')


def table(headers, rows):
    return '\n'.join(['|'+'|'.join(headers)+'|', '|'+'|'.join(['---']*len(headers))+'|'] +
                     ['|'+'|'.join(cell(v) for v in row)+'|' for row in rows])


def export_tables(result, out):
    metrics = result['metrics']
    def display(m):
        return m['display'] if m and m['status']=='verified' else ''

    body = ['# 正文小表', '', '以下表格供正文引用；完整核验资料另存。']
    for part in sorted({m['part'] for m in metrics if m['scope']=='研究部分'}):
        selected = [m for m in metrics if m['scope']=='研究部分' and m['part']==part and m['dose']=='累计']
        overall = next(m for m in selected if m['kind']=='AE' and m['category']=='总体')
        members = {tuple(x['subject']) for x in result['identities'] if x['part']==part}
        events = [e for e in result['ae_events'] if (e['研究现场'],e['研究号']) in members and e['不良事件类型']=='征集性不良事件']
        people = {(e['研究现场'],e['研究号']) for e in events}
        denom = {tuple(x) for x in result['evidence'][overall['id']]['denominator']}
        valid = overall['status']=='verified' and people<=denom and not any(i['code']=='category' for i in result['issues'])
        solicited = ['征集性不良事件',len(events) if valid else '',len(people) if valid else '',
                     f'{len(people)/len(denom):.1%}（{len(people)}/{len(denom)}）' if valid and denom else '']
        rows = []
        for label,kind,category in [('总体','AE','总体'),('非征集性不良事件','AE','非征集性'),('严重不良事件','SAE','总体')]:
            m=next(m for m in selected if m['kind']==kind and m['category']==category)
            rows.append([label,m['events'] if m['status']=='verified' else '',m['n'] if m['status']=='verified' else '',display(m)])
        rows.insert(1,solicited)
        body += ['', '## '+part+'：AE总体', table(['不良事件类型','例次','人数','发生率（n/N）'],rows)]
    # User-confirmed age strata combine research parts; people are deduplicated again.
    from analyze import metric
    ages = {'6岁':set(), '18~24月龄':set(), '2月龄':set(), '3月龄':set()}
    unknown = []
    for info in result['identities']:
        label = info['group'].split('：')[-1].split('（')[0].strip()
        if label in ages:
            ages[label].add(tuple(info['subject']))
        else:
            unknown.append(info)
    vaccines = result['source_records']['vaccination']
    grade_events = [e for e in result['ae_events'] if e['严重程度'] in {'3级','4级','5级'}]
    rows, age_evidence = [], []
    blocked = bool(unknown) or any(i['code'] in {'identity','vaccination','grade','dose'} for i in result['issues'])
    for age,members in ages.items():
        values = []
        for dose in ['1','2','3']:
            denom = {(r['现场'],r['研究号']) for r in vaccines if r['是否完成接种']=='是' and r['剂次']==dose} & members
            events = [r for r in grade_events if (r['研究现场'],r['研究号']) in members and r['发生剂次']==dose]
            m = metric(events,denom,blocked)
            age_evidence.append(dict(age=age,dose=dose,**m))
            values.append(display(m))
        if members:
            rows.append([age]+values)
    body += ['', '## 3级及以上不良事件：年龄层×剂次',
             '同年龄层合并第一、第二部分及两个现场；分母为该年龄层该剂实际接种人数。',
             table(['年龄层','第1剂','第2剂','第3剂'],rows)]
    import json
    (out/'age-grade-evidence.json').write_text(json.dumps({'metrics':age_evidence,'unmapped_groups':unknown},ensure_ascii=False,indent=2),encoding='utf-8')
    (out/'body-tables.md').write_text('\n\n'.join(body)+'\n',encoding='utf-8')

    appendix = ['# 附表', '表中空白不表示零；未接种、方案不适用和资料缺失需据方案及核验记录区分。']
    groups = sorted({(p['part'],p['group']) for p in result['progress']})
    if not any(i['code'] in {'identity','vaccination'} for i in result['issues']):
        rows = []
        for part, group in groups:
            selected = [p for p in result['progress'] if p['part']==part and p['group']==group]
            rows.append([part,group,sum(p['enrolled'] for p in selected)]+
                        [sum(p['vaccinated'].get(d,0) for p in selected) for d in ['1','2','3']]+
                        [sum(p['dropout'] for p in selected)])
        appendix += ['## 入组与接种进度（同组跨现场汇总）',table(['研究部分','实际组别','入组人数','第1剂人数','第2剂人数','第3剂人数','脱落人数'],rows)]
        if result['plans']:
            appendix += ['## 入组计划完成情况',table(['现场','研究部分','年龄层','计划','实际','完成率','剩余'],
                        [[p['site'],p['part'],p['age'],p['planned'],p['actual'],f"{p['rate']:.1%}",p['remaining']] for p in result['plans']])]
    sae_rows = []
    for r in result['sae_events']:
        sae_rows.append([r.get(k,'') for k in ['研究现场','研究号','分组','SAE的医学术语（诊断）','SAE发生时间',
                         'SAE结束日期','SAE分类','转归','相关性','发生剂次','_vaccination_date','_days']])
    appendix += ['## SAE一览表',table(['现场','研究号','组别','事件名称','开始日期','结束日期','严重性标准','转归','相关性','剂次','接种日期','距接种天数'],sae_rows)]
    # Detailed symptom tables retain grade distributions, without expected rates or signals.
    for part, group in groups:
        selected = [m for m in metrics if m['scope']=='组别' and m['part']==part and m['group']==group
                    and m['dose']=='累计' and m['category']=='症状' and m['kind'] in {'AE','AR'}]
        lookup = {(m['name'],m['kind']):m for m in selected}
        names = sorted({m['name'] for m in selected if m['kind']=='AE' and m['events']})
        rows = []
        for name in names:
            ae, ar = lookup[(name,'AE')],lookup[(name,'AR')]
            sources = {s for ss in result['evidence'][ae['id']]['event_sources'] for s in ss}
            events = [r for r in result['ae_events'] if r['_source'] in sources]
            grades = '、'.join(g for g in ['1级','2级','3级','4级','5级'] if any(r['严重程度']==g for r in events))
            rows.append([len(rows)+1,name,ae['n'] if ae['status']=='verified' else '',ar['n'] if ar['status']=='verified' else '',display(ar),grades])
        appendix += [f'## {part} / {group}：症状AE与AR','报告例数为AE去重人数；有关报告例数为AR去重人数；发生率=有关AR人数/本组至少接种1剂人数。严重程度仅列出现的等级。',table(['序号','不良事件','报告例数','有关报告例数','发生率','严重程度'],rows)]
    (out/'report-appendices.md').write_text('\n\n'.join(appendix)+'\n',encoding='utf-8')
