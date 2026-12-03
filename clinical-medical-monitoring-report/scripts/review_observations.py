"""Repeatable descriptive checks used by the medical monitoring report."""
from collections import defaultdict
from fractions import Fraction
import re
from analyze import subject


def dose_completion(progress):
    totals = {}
    for row in progress['rows']:
        if row['status'] not in {'no_dose_records','not_applicable'}:
            totals.setdefault(row['dose'], []).append(row)
    return {
        dose: (sum(r['n'] for r in rows), sum(r['N'] for r in rows))
        for dose, rows in sorted(totals.items(), key=lambda item: int(item[0]))
        if all(r['status'] == 'verified' for r in rows)
    }


def age_pause(age_rows, blocked):
    if blocked:
        return '', ''
    valid = [r for r in age_rows if r['status']=='verified' and r['N']]
    if not valid:
        return '', ''
    highest = max(valid, key=lambda r: Fraction(r['n'], r['N']))
    status = '已触发' if Fraction(highest['n'], highest['N']) > Fraction(15, 100) else '✅ 未触发'
    reason = f"最高为{highest['age']}第{highest['dose']}剂，{highest['display']}。触发阈值为大于15%。"
    return status, reason


def serious_pause(result, source, joined):
    """Assess the confirmed-related criterion from CTMS and the independent PV export."""
    certain = {'肯定有关', '确定有关', '肯定相关', '确定相关'}
    other = {'无关','肯定无关','肯定不相关','不相关','可能无关','可能不相关',
             '可能有关','可能相关','很可能有关','很可能相关'}

    def related(value):
        return re.sub(r'^\d+[.．、]\s*', '', value.strip())

    def outcome(value, death_date=''):
        return bool(death_date) or '死亡' in value or value == '致死'

    records = result['ae_events']
    ctms_hits = [r for r in records if r['是否为严重不良事件（SAE）']=='是'
                 and related(r['相关性']) in certain and
                 (r['严重程度']=='4级' or outcome(r['转归'],r.get('死亡日期','')))]
    pv_rows = joined['linked']
    pv_hits = {r['_report_base'] for r in pv_rows if related(r['报告者评估结果']) in certain and
               outcome(r['事件转归'])}
    if ctms_hits or pv_hits:
        return '已触发', '本批存在确定相关的4级或死亡SAE记录，须核对个案。'
    complete_pv = bool(pv_rows) and len(pv_rows)==source['counts']['raw_pt_rows'] and not source['issues'] and not joined['issues']
    pv_excluded = complete_pv and all(related(r['报告者评估结果']) in other for r in pv_rows)
    ctms_complete = bool(records) and all(
        r['是否为严重不良事件（SAE）'] in {'是','否'} and
        (r['是否为严重不良事件（SAE）']=='否' or
         (related(r['相关性']) in other or (related(r['相关性']) in certain
          and r['严重程度'] in {'1级','2级','3级','5级'}
          and r['转归'] not in {'','未知','不详'})))
        for r in records)
    if pv_excluded and ctms_complete and not result['death_candidates']:
        count = len({r['_report_base'] for r in pv_rows})
        return '✅ 未触发', f'本批CTMS未检出符合条件的记录。PV清单{count}例次SAE均未评估为确定相关。'
    return '待核实', '现有记录不足以排除确定相关的4级或死亡SAE。'


def local_reaction_pause(result):
    """Use all possible grade >=3 AR as a conservative upper bound on the subset."""
    vaccinated = {subject(r) for r in result['source_records']['vaccination']
                  if r['是否完成接种']=='是'}
    possible = {subject(r) for r in result['ae_events']
                if r['_related'] is not False and r['严重程度'] not in {'1级','2级'}}
    if vaccinated and possible <= vaccinated and not any(
            i['code'] in {'identity','vaccination'} for i in result['issues']):
        rate = Fraction(len(possible), len(vaccinated))
        if rate < Fraction(1, 10):
            return '✅ 未触发', (
                f'全部可能相关的≥3级AR最多涉及{len(possible)}/{len(vaccinated)}人'
                f'（{float(rate):.1%}），低于10%。该暂停标准所指局部反应属于其中的子集。')
    return '待核实', '需进一步核实符合部位、严重程度及不能简单处理条件的受试者人数。'


def sae_pattern(linked, metrics, top):
    members = [r for r in linked if r['identity']['part']==top['part'] and
               r['identity'].get('report_group', r['identity']['group'])==top['group']]
    reports = defaultdict(list)
    for row in members:
        reports[row['_report_base']].append(row)
    infection = sum(any(str(r['事件不良事件术语SOC编码'])=='10021881' for r in rows) for rows in reports.values())
    months = defaultdict(set)
    for code, rows in reports.items():
        dates = [r['事件发生时间'][:7] for r in rows if len(r['事件发生时间'])>=7]
        if dates:
            months[min(dates)].add(code)
    total = next((m for m in metrics if m['scope']=='全部' and m['status']=='verified' and m['rate'] is not None),None)
    overview = f"该组共{len(reports)}例次SAE，其中{infection}例次含感染及侵染类PT"
    overview += f"，全体SAE发生率为{total['display']}。" if total else '。'
    if months:
        peak = max(sorted(months),key=lambda m:len(months[m]))
        overview += f"按报告最早事件月份统计，{peak}报告最多（{len(months[peak])}例次）。"
        if sum(map(len,months.values())) == len(reports) and len(months)>1:
            month_number = lambda month: int(month[:4])*12 + int(month[5:7])-1
            start = min(month_number(m) for m in months)
            end = max(month_number(m) for m in months)
            windows = [(index,{code for month,codes in months.items() if index<=month_number(month)<=index+2 for code in codes})
                       for index in range(start,max(start,end-2)+1)]
            best, excluded = max(windows,key=lambda item:len(item[1]))
            if 0<len(excluded)<len(reports):
                remaining = {r['患者参与者编号'] for r in members if r['_report_base'] not in excluded}
                label_month = lambda index: f'{index//12:04d}-{index%12+1:02d}'
                overview += (f"{label_month(best)}至{label_month(best+2)}共{len(excluded)}例次。"
                             f"剔除该窗口内报告后，按同一接种分母重算，该组为{len(remaining)/top['N']:.1%}"
                             f"（{len(remaining)}/{top['N']}）。")
    sites = sorted({r['identity']['site'] for r in members})
    site_values = [m for m in metrics if m['scope']=='现场组别' and m['site'] in sites and
                   m['part']==top['part'] and m['group']==top['group'] and m['status']=='verified' and m['rate'] is not None]
    if len(site_values)>1:
        overview += '该组在'+'、'.join(m['site']+m['display'] for m in site_values)+'均有报告。'
    return overview+'这些分布有助于定位需跟进的个案，目前尚不能判断组间差异的原因。'


def sae_dose(row, vaccines):
    from datetime import date, timedelta
    import re
    interval = row['末次给药至发生反应的间隔时间']
    match = re.fullmatch(r'(\d+)\s*天?', interval.strip())
    if not match:
        return ''
    try:
        day = date.fromisoformat(row['事件发生时间'][:10]) - timedelta(days=int(match[1]))
    except ValueError:
        return ''
    key = tuple(row['identity']['subject'])
    doses = {r['剂次'] for r in vaccines if subject(r)==key and r['是否完成接种']=='是' and
             r.get('接种时间','')[:10]==day.isoformat() and r.get('剂次','').isdigit()}
    return f'第{next(iter(doses))}剂' if len(doses)==1 else ''


def ar_context(result, prior, later):
    lines = []
    if later.get('part') == '第一部分':
        peer = [m for m in result['metrics'] if m['scope']=='组别' and m['kind']=='AR' and
                m['name']==later['name'] and m['dose']==later['dose'] and m['status']=='verified' and
                m['part']=='第一部分' and m['group'].startswith(('3C组','3D组','3E组')) and m['rate'] is not None]
        if peer:
            lines.append('同剂次对照组为'+'、'.join(m['group'].split('：')[0]+m['display'] for m in peer)+'。')
    if later['name'].startswith('发热'):
        from datetime import date
        def day(row):
            try: return date.fromisoformat(row['开始日期'][:10])
            except ValueError: return None
        ids = {tuple(key) for key in result['evidence'][later['id']]['numerator']}
        events = [r for r in result['ae_events'] if subject(r) in ids and r['发生剂次']==later['dose']]
        related = set()
        for fever in events:
            when = day(fever)
            if fever['_name']!=later['name'] or not when or fever['_related'] is not True:
                continue
            for other in events:
                other_day = day(other)
                if subject(other)==subject(fever) and other['_name'] in {'咳嗽','流涕'} and other_day and abs((other_day-when).days)<=4:
                    related.add(subject(fever))
        if related:
            lines.append(f"其中{len(related)}人发热前后4天内还记录咳嗽或流涕，需核对个案病程。")
    return ''.join(lines)
