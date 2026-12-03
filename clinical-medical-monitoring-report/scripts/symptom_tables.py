"""示例模板 symptom scopes; pool people and raw events, never displayed rates."""
from collections import defaultdict
import re
from analyze import metric,subject
from expected_ranges import expected_range


def symptom_tables(result,reference):
    scopes=defaultdict(list)
    has_treatment=any(i.get('treatment') for i in result['identities'])
    for info in result['identities']:
        code=re.match(r'^(\d+[A-Z])组',info['group'])
        code=code[1] if code else None
        label=info['group']
        if info['part']=='第一部分' and code in {'2A','3A'}: label='试验制剂低剂量（2A＋3A）'
        if info['part']=='第一部分' and code in {'2B','3B'}: label='试验制剂高剂量（2B＋3B）'
        if info['part']=='第一部分' and (code=='3E' or info['group']=='3月龄'):
            label='CTRL（3E＋3月龄；未含第二部分）'
        part=info['part']
        if has_treatment and (label.startswith('CTRL') or info.get('treatment')=='CTRL'):
            part,label='跨研究部分','CTRL（3E＋3月龄＋第二部分CTRL）'
        elif info.get('treatment')=='NS': label='第二部分NS'
        scopes[(part,label)].append(info)
    output=[]
    identity_bad=any(i['code'] in {'identity','vaccination'} for i in result['issues'])
    vaccinated={subject(r) for r in result['source_records']['vaccination'] if r['是否完成接种']=='是'}
    for (part,label),people in sorted(scopes.items()):
        members={tuple(p['subject']) for p in people}
        denominator=members & vaccinated
        events=[r for r in result['ae_events'] if subject(r) in members]
        names=sorted({r['_name'] for r in events if r['_name']})
        rows=[]
        name_bad=any(not r['_name'] for r in events)
        # Unknown relatedness anywhere in a scope prevents a falsely complete AR table.
        relation_bad=any(r['_related'] is None for r in events)
        groups=sorted({p['group'] for p in people})
        for name in names:
            subset=[r for r in events if r['_name']==name]
            related=[r for r in subset if r['_related'] is True]
            ae=metric(subset,denominator,identity_bad or name_bad)
            ar=metric(related,denominator,identity_bad or name_bad or relation_bad)
            if label.startswith('CTRL') and has_treatment:
                ranges={expected_range(reference,'第一部分','3E组',name)}
            elif label=='第二部分NS': ranges={'不适用'}
            else: ranges={expected_range(reference,part,g,name) for g in groups}
            expected=next(iter(ranges)) if len(ranges)==1 else '参考范围冲突，待核对'
            grades='、'.join(g for g in ['1级','2级','3级','4级','5级'] if any(r['严重程度']==g for r in subset))
            rows.append({'name':name,'ae':ae,'ar':ar,'grades':grades,'expected':expected})
        rows.sort(key=lambda r:(-r['ar']['n'],-r['ae']['n'],r['name']))
        output.append({'part':part,'label':label,'source_groups':groups,'members':sorted(members),
                       'denominator':sorted(denominator),'rows':rows})
    return output
