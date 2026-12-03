"""Group, grade and denominator facts plus importable source snapshots."""
from collections import Counter, defaultdict
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
import csv
import json
import re


def pct(n, N):
    return round(n / N * 100, 2) if n is not None and N else None


def enrich(result, rec, audit, settings, blocked, issues):
    def warn(metric, reason):
        issues.append(dict(metric=metric, reason=reason, refs=[], blocks=True))
        blocked.add(metric)
    groups = {(r['site'],r['subject']):r['group'] for r in audit['subject_groups']}
    bad = bool({'enrolled', 'enrollment_groups'} & blocked)
    if bad:
        warn('specific_groups', '具体组别缺失或冲突，分组统计留空')
    ages = {r['group']:r['age'] for r in audit['subject_groups']}
    plans = {}
    for p in settings.get('group_plans', []):
        g, n = p.get('group'), p.get('planned')
        if not g or type(n) is not int or n < 0 or not p.get('source') or g in plans:
            raise ValueError('group_plans须有唯一group、非负整数planned及方案source')
        plans[g] = n
    counts = Counter(groups.values())
    result['enrollment_by_group'] = None if bad else [dict(group=g, age=ages.get(g,''), enrolled=counts[g], planned=plans.get(g), pct=pct(counts[g],plans.get(g))) for g in sorted(set(counts)|set(plans))]
    vaccinated = defaultdict(set)
    age_vac = defaultdict(set)
    for r in rec['vaccination']:
        if r['done'] != '是':
            continue
        g = groups.get((r['site'],r['subject']))
        if not g:
            bad = True
            continue
        vaccinated[(r['site'],g,r['dose'])].add(r['subject'])
        if g not in ages:
            bad = True
        age_vac[(r['site'],ages.get(g,''),r['dose'])].add(r['subject'])
    result['vaccinations_by_age'] = None if bad or 'vaccinations' in blocked else [dict(site=s,age=a,dose=d,n=len(ids)) for (s,a,d),ids in sorted(age_vac.items())]
    ae = list(audit.get('ae_events',{}).values())
    grade_valid = all(r['grade'] in [f'{i}级' for i in range(1,6)] for r in ae)
    ae_groups = defaultdict(list)
    for r in ae:
        g = groups.get((r['site'],r['subject']))
        if not g:
            bad = True
        ae_groups[(r['site'],g,r['dose'])].append(r)
    grid = []
    if not bad and grade_valid and not ({'ae_rates','vaccinations','enrolled'} & blocked):
        for (s,g,d), ids in sorted(vaccinated.items()):
            events = ae_groups[(s,g,d)]
            for grade in ['全部AE']+[f'{i}级' for i in range(1,6)]:
                selected = [r for r in events if grade=='全部AE' or r['grade']==grade]
                n = len({r['subject'] for r in selected})
                grid.append(dict(site=s,group=g,age=ages.get(g,''),dose=d,grade=grade,n=n,events=len(selected),N=len(ids),pct=pct(n,len(ids))))
        result['ae_grade_table'] = grid
    else:
        result['ae_grade_table'] = None
        warn('ae_grade_table','分组、分级或接种关联不完整，分组分级表留空')
    result['combined_types'] = {}
    for role, metric in [('deviation','deviations'),('violation','violations')]:
        result['combined_types'][role] = None if metric in blocked else dict(Counter(r.get('kind') or '未填写类型' for r in audit.get(role+'_events',{}).values()))
    all30 = Counter()
    for data in result['sites'].values():
        all30.update(data.get('ae30') or {})
    result['combined_types']['ae30'] = None if 'ae30' in blocked else dict(all30)
    for s,data in result['sites'].items():
        first = set().union(*(ids for (ss,g,d),ids in vaccinated.items() if ss==s and d=='1'))
        # Use original vaccination identities even if group association is unavailable.
        first = {r['subject'] for r in rec['vaccination'] if r['site']==s and r['dose']=='1' and r['done']=='是'}
        for metric, people in [('grade3', {r['subject'] for r in ae if r['site']==s and r['grade']=='3级'}), ('sae', {r['subject'] for r in rec['sae'] if r['site']==s})]:
            source_bad = metric=='grade3' and 'grade3' in blocked or metric=='sae' and 'sae_people' in blocked
            n = None if source_bad else len(people)
            valid = not source_bad and 'vaccinations' not in blocked and people <= first
            if not valid:
                warn(metric+'_rate',f'{s}分子无法完整匹配第一剂接种名单或来源异常')
            data[metric+'_people'] = n
            data[metric+'_rate'] = dict(n=n,N=None if 'vaccinations' in blocked else len(first),pct=pct(n,len(first)) if valid else None)
        enrolled = set(audit.get('enrolled',{}).get(s,{}))
        drops = set(audit.get('dropouts',{}).get(s,{}))
        data['dropout_pct'] = pct(data.get('dropouts'),data.get('enrolled')) if drops <= enrolled else None
        if not drops <= enrolled:
            warn('dropout_pct',f'{s}脱落人员未全部匹配入组名单')
    totals = {}
    for metric in ['screened','enrolled','planned','dropouts','grade3','grade3_people','sae_people','sae_events','deviations','violations']:
        vals = [d.get(metric) for d in result['sites'].values()]
        totals[metric] = sum(vals) if vals and all(v is not None for v in vals) else None
    if plans and result['enrollment_by_group'] and all(r['planned'] is not None for r in result['enrollment_by_group']):
        totals['planned'] = sum(plans.values())
    totals['enrollment_pct'] = pct(totals['enrolled'],totals['planned'])
    totals['ae30'] = sum(all30.values()) if result['combined_types']['ae30'] is not None else None
    totals['vaccinations'] = {d:sum(v['vaccinations'][d] for v in result['sites'].values()) for d in result['doses']} if all(v.get('vaccinations') is not None for v in result['sites'].values()) else None
    result['totals'] = totals
    result['display'].setdefault('report_date', datetime.now(timezone(timedelta(hours=8))).strftime('%Y-%m-%d'))


def export_details(out, prepared, audit, result):
    from openpyxl import Workbook
    from qc_report import ROLES
    workbook=Workbook()
    workbook.remove(workbook.active)
    folder = out / 'base_import'
    folder.mkdir()
    tables = []
    snapshots = dict(prepared['records'])
    snapshots['ae30_included'] = list(audit.get('ae30_events', {}).values())
    snapshots['grade3_included'] = [r for r in audit.get('ae_events',{}).values() if r['grade']=='3级']
    snapshots['dropout_included'] = [r for r in prepared['records']['dropout'] if '脱落' in r['kind']]
    ae30_role = (audit.get('ae30_source') or {}).get('role', 'lg_ae')
    for role,rows in snapshots.items():
        keys = sorted({k for r in rows for k in r} | {'site','subject','refs'})
        original_role={'ae30_included':ae30_role,'grade3_included':'ae','dropout_included':'dropout'}.get(role,role)
        labels={k:v[0] for k,v in ROLES[original_role][1].items()}
        labels.update(site='研究现场',subject='研究号',refs='来源行')
        title={'ae30_included':'30分钟AE纳入明细','grade3_included':'3级AE纳入明细','dropout_included':'脱落纳入明细'}.get(role,ROLES[original_role][0]).replace('/','／')
        sheet=workbook.create_sheet(title)
        sheet.append([labels.get(k,k) for k in keys])
        for row in rows:
            sheet.append([json.dumps(row.get(k,''),ensure_ascii=False) if isinstance(row.get(k),(list,dict)) else str(row.get(k,'')) for k in keys])
        # Identifiers and raw strings must never become formulas or numeric cells.
        for cells in sheet:
            for c in cells:c.data_type='s';c.number_format='@'
        file = folder / (role+'.csv')
        with file.open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.DictWriter(f,fieldnames=keys);w.writeheader()
            for r in rows:
                w.writerow({k:json.dumps(v,ensure_ascii=False) if isinstance(v,(list,dict)) else v for k,v in r.items()})
        tables.append(dict(role=role,title=title,file='base_import/'+file.name,rows=len(rows)))
    workbook.save(out/'base_import.xlsx')
    (out/'base_manifest.json').write_text(json.dumps(dict(tables=tables,links={}),ensure_ascii=False,indent=2),encoding='utf-8')
