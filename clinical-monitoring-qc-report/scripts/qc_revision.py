from collections import Counter, defaultdict
from html import escape
import json
from pathlib import Path


def extend(result, rec, audit, settings, blocked, issues):
    # Project-specific defaults require explicit project identification.
    projects=json.loads(Path(__file__).with_name('project_plans.json').read_text(encoding='utf-8'))
    project=projects.get(settings.get('project_id'),{})
    plans = project.get('sites',{})
    plans = settings.get('site_group_plans', plans)
    if not isinstance(plans,dict):raise ValueError('site_group_plans须为现场到组别人数的映射')
    for site,pp in plans.items():
        if not isinstance(site,str) or not site.strip() or not isinstance(pp,dict) or any(not isinstance(g,str) or not g.strip() or type(n) is not int or n<0 for g,n in pp.items()):
            raise ValueError('现场分组计划须有有效现场、组别及非负整数人数')
    audit['plan_source'] = settings.get('site_group_plan_source',project.get('source') if 'site_group_plans' not in settings else None)
    groups = {(r['site'],r['subject']):r['group'] for r in audit['subject_groups']}
    counts=Counter((s,g) for (s,sub),g in groups.items())
    rows=[]
    for s,data in result['sites'].items():
        pp=plans.get(s,{})
        valid=not ({'enrolled','enrollment_groups'} & blocked)
        if pp and valid and all(g in pp for ss,g in counts if ss==s):
            if any(type(n) is not int or n<0 for n in pp.values()):raise ValueError('现场分组计划须为非负整数')
            data['planned']=sum(pp.values())
            data['enrollment_pct']=round(data['enrolled']/data['planned']*100,2) if valid and data['planned'] else None
        for g in sorted(set(pp)|{g for ss,g in counts if ss==s}):
            n=counts[(s,g)] if valid else None;N=pp.get(g)
            rows.append(dict(site=s,group=g,n=n,N=N,pct=round(n/N*100,2) if n is not None and N else None))
        for role,metric in [('deviation','deviations'),('violation','violations')]:
            events=[r for r in audit.get(role+'_events',{}).values() if r['site']==s]
            people={r['subject'] for r in events}
            ids=set(audit.get('enrolled',{}).get(s,{}))
            n=None if metric in blocked else len(people);N=data.get('enrolled')
            ok=n is not None and N is not None and people<=ids
            data[role+'_rate']=dict(n=n,N=N,pct=round(n/N*100,2) if ok and N else None)
            data[role+'_types']=None if metric in blocked else dict(Counter(r.get('kind') or '未填写类型' for r in events))
            if not ok:issues.append(dict(metric=role+'_rate',reason=s+'来源不完整或人员不属于入组名单',blocks=True,refs=[]))
    result['site_enrollment']=rows
    age=defaultdict(lambda:dict(n=0,N=0))
    for r in result.get('ae_grade_table') or []:
        if r['grade']=='全部AE':
            v=age[(r['site'],r['age'],r['dose'])];v['n']+=r['n'];v['N']+=r['N']
    result['ae_by_age']=[dict(site=s,age=a,dose=d,**v,pct=round(v['n']/v['N']*100,2) if v['N'] else None) for (s,a,d),v in sorted(age.items())]


def export_table(out, result):
    # Deterministic two-level headers, separate cells; omit all-zero grade columns per report-v3.
    rows=result.get('ae_grade_table')
    if rows is None:return
    parts=['<meta charset="utf-8"><style>table{border-collapse:collapse}td,th{border:1px solid #bbb;padding:6px;text-align:center}</style>']
    for site in sorted({r['site'] for r in rows}):
        site_rows=[r for r in rows if r['site']==site]
        grades=['全部AE']
        for i in range(1,6):
            g=f'{i}级'
            if any((r.get('n') or 0)>0 or (r.get('events') or 0)>0 for r in site_rows if r['grade']==g):
                grades.append(g)
        parts.append('<h2>'+escape(site)+'</h2><table><tr><th rowspan="2">组别</th><th rowspan="2">剂次</th><th rowspan="2">接种人数N</th>'+''.join('<th colspan="3">'+g+'</th>' for g in grades)+'</tr><tr>'+('<th>例数</th><th>例次</th><th>发生率</th>'*len(grades))+'</tr>')
        groups=sorted({(r['group'],r['age']) for r in site_rows})
        for group,age in groups:
            doses=sorted({r['dose'] for r in site_rows if r['group']==group},key=int)
            for i,d in enumerate(doses):
                rr={r['grade']:r for r in site_rows if r['group']==group and r['dose']==d}
                parts.append('<tr>'+('<td rowspan="'+str(len(doses))+'">'+escape(group+'组 '+age)+'</td>' if i==0 else '')+'<td>第'+d+'剂</td><td>'+str(rr['全部AE']['N'])+'</td>')
                for g in grades:
                    r=rr[g];parts.append(f"<td>{r['n']}</td><td>{r['events']}</td><td>"+(f"{r['pct']:.2f}%" if r['pct'] is not None else '/')+'</td>')
                parts.append('</tr>')
        parts.append('</table>')
    (out/'ae_table.html').write_text('\n'.join(parts),encoding='utf-8')
