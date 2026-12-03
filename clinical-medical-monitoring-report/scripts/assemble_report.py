"""Readable report draft from shared verified results, with parallel HTML/MD output."""
from html import escape
from report_tables import table


class Report:
    def __init__(self):
        self.md, self.html = [], []
    def heading(self, title, level=2):
        self.md.append('#'*level+' '+title)
        self.html.append(f'<h{level}>{escape(title)}</h{level}>')
    def paragraph(self, text):
        self.md.append(text)
        self.html.append('<p>'+escape(text).replace('\n','<br>')+'</p>')
    def table(self, headers, rows):
        self.md.append(table(headers,rows))
        self.html.append('<div class="table-wrap"><table><thead><tr>'+''.join('<th>'+escape(str(h))+'</th>' for h in headers)+
                         '</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+escape(str(v if v is not None else ''))+'</td>' for v in row)+'</tr>' for row in rows)+'</tbody></table></div>')
    def figure(self, path, caption):
        self.md.append(f'![{caption}]({path})')
        self.html.append(f'<figure><img src="{escape(path)}" alt="{escape(caption)}"><figcaption>{escape(caption)}</figcaption></figure>')
    def save(self, out):
        (out/'report.md').write_text('\n\n'.join(self.md)+'\n',encoding='utf-8')
        style = '''body{margin:0;background:#edf1f5;color:#203247;font:16px/1.8 "Microsoft YaHei",sans-serif}main{max-width:1120px;margin:32px auto;padding:48px;background:white}h1{font-size:30px}h2{margin-top:40px;border-bottom:2px solid #347b9b;padding-bottom:10px}h3{margin-top:28px}p{max-width:980px}table{border-collapse:collapse;width:100%;font-size:14px}th,td{border:1px solid #dce3e9;padding:9px 12px;text-align:left}th{background:#edf4f8}tbody tr:nth-child(even){background:#fafcfd}.table-wrap{overflow-x:auto}figure{margin:24px 0}img{width:100%;height:auto}figcaption{font-size:14px;color:#5b6b7c}@media print{body{background:white}main{margin:0;padding:0}tr,img{break-inside:avoid}h2,h3{break-after:avoid}}'''
        (out/'report.html').write_text('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>医学监查报告草稿</title><style>'+style+'</style><main>'+''.join(self.html)+'</main></html>',encoding='utf-8')


def assemble(result, source, joined, progress, charts, out, test=False, cutoff=None, questions=None, prose=None, metadata=None, expected=None):
    from analyze import dump, metric, subject
    from current_charts import (group_label, is_control_group, sae_code,
                                sae_group_key, sae_short_group, sae_xlabel)
    from review_observations import age_pause, ar_context, dose_completion, local_reaction_pause, sae_dose, serious_pause
    import re
    from collections import defaultdict
    from fractions import Fraction
    report = Report()
    prose,metadata=prose or {},metadata or {}
    report.heading('医学监查报告｜测试草稿' if test else '医学监查报告｜待审核',1)
    if test:
        report.paragraph('本稿使用现有CTMS与新SAE表组合验证技能；数据截止日不一致，不用于正式医学结论。')
    report.heading('一、基本信息')
    labels={'project':'项目名称','protocol_version':'临床试验编号/版本号','period':'报告周期',
            'reviewer':'医学监查员','report_date':'报告日期','previous_period':'上次数据周期'}
    for key,label in labels.items():
        value=metadata.get(key,'')
        if key=='period' and not value and not test and cutoff:
            value=f'截至{cutoff}'
        report.paragraph(f'{label}：{value}')
    if metadata.get('report_number'):
        report.paragraph(f"报告期号：{metadata['report_number']}")
    report.heading('二、监查概述')
    sites=sorted({i['site'] for i in result['identities']})
    if sites:
        report.paragraph('数据范围：'+'、'.join(sites)+f"共{len(sites)}个现场，累计入组{result['summary']['enrolled']}人。本报告核对了入组、接种、脱落备注、通用不良事件及SAE清单。")
    report.paragraph('数据源来源：CTMS导出记录、提供的SAE清单。')
    report.paragraph('监查方式：导出清单核对。')
    report.heading('三、医学数据审核结果')
    report.heading('1. 接种进度',3)
    completion = dose_completion(progress)
    dose_text = [f'第{d}剂接种{n}人，接种进度{n/N:.1%}（{n}/{N}）' for d,(n,N) in completion.items() if N]
    counts = progress.get('dropout_counts', {})
    before = f"，首剂前退出{counts['before_first']}人" if counts.get('before_first') not in {None, 0} else ''
    report.paragraph(f"本批累计入组{result['summary']['enrolled']}人{before}。"+'。'.join(dose_text)+'。各组详情见附表1。')
    report.heading('2. 暂停/提前终止',3)
    report.heading('3. 不良事件情况',3)
    report.heading('3.1 总体情况',4)
    overall = next(m for m in result['metrics'] if m['scope']=='全部' and m['kind']=='AE' and m['dose']=='累计' and m['category']=='总体')
    if overall['status']=='verified':
        report.paragraph(f"共记录AE {overall['events']}例次，涉及{overall['n']}人，累计发生率{overall['display']}。")
    else:
        report.paragraph('AE总体统计存在待核对记录，本节暂不定稿。')
    for part in sorted({i['part'] for i in result['identities']}):
        ms = [m for m in result['metrics'] if m['scope']=='研究部分' and m['part']==part and m['dose']=='累计' and m['kind']=='AE']
        rows = []
        for label in ['总体','征集性局部','征集性全身','非征集性']:
            m = next(m for m in ms if m['category']==label)
            rows.append([label,m['events'] if m['status']=='verified' else '',m['n'] if m['status']=='verified' else '',m['display'] if m['status']=='verified' else '待核对'])
        base=next(m for m in ms if m['category']=='总体')
        members={tuple(i['subject']) for i in result['identities'] if i['part']==part}
        events=[e for e in result['ae_events'] if subject(e) in members and e['不良事件类型']=='征集性不良事件']
        denominator={tuple(s) for s in result['evidence'][base['id']]['denominator']}
        solicited=metric(events,denominator,base['status']!='verified' or any(i['code']=='category' for i in result['issues']))
        rows.insert(1,['征集性合计',solicited['events'] if solicited['status']=='verified' else '',
                      solicited['n'] if solicited['status']=='verified' else '',solicited['display'] if solicited['status']=='verified' else '待核对'])
        sae = next(m for m in joined['metrics'] if m['scope']=='研究部分' and m['part']==part)
        rows.append(['SAE（独立清单）',sae['events'],sae['n'] if sae['status']=='verified' else '',sae['display']])
        report.paragraph(part)
        report.table(['类别','例次','例数','发生率（n/N）'],rows)
    # 各组别AE、≥3级AE与SAE一览表（合并现场，试验组与同龄对照组并列）
    group_ae_lookup = {(m['part'], m['group'], m['category']): m for m in result['metrics']
                       if m['scope']=='组别' and m['dose']=='累计' and m['kind']=='AE'}
    group_g3_lookup = {(m['part'], m['group']): m for m in result['metrics']
                       if m['scope']=='组别' and m['dose']=='累计' and m['kind']=='≥3级AE' and m['category']=='总体'}
    group_sae_lookup = {(m['part'], m['group']): m for m in joined['metrics'] if m['scope']=='组别'}
    group_keys = sorted(
        [(m['part'], m['group'], m) for m in result['metrics']
         if m['scope']=='组别' and m['dose']=='累计' and m['kind']=='AE' and m['category']=='总体'],
        key=lambda item: sae_group_key(item[2]))
    overview_rows = []
    for part, group, base_m in group_keys:
        g_label = sae_xlabel(base_m).replace('\n', ' ')
        if is_control_group(base_m) and '对照' not in g_label:
            g_label += '（对照）'
        def fmt(m):
            return m['display'] if m and m['status']=='verified' and m['rate'] is not None else '待核对'
        overview_rows.append([
            g_label,
            base_m['N'] if base_m['status']=='verified' else '待核对',
            fmt(group_ae_lookup.get((part, group, '总体'))),
            fmt(group_ae_lookup.get((part, group, '征集性局部'))),
            fmt(group_ae_lookup.get((part, group, '征集性全身'))),
            fmt(group_g3_lookup.get((part, group))),
            fmt(group_sae_lookup.get((part, group))),
        ])
    if overview_rows:
        report.paragraph('各组别AE、≥3级AE与SAE一览（合并两现场）：')
        report.table(['组别','接种人数N','总体AE（n/N）','征集性局部（n/N）','征集性全身（n/N）','≥3级AE（n/N）','SAE（n/N）'], overview_rows)
    report.paragraph('各类别发生人数不相加；SAE来自独立清单，不另加到通用AE总例次中。')

    # 3.2 组别间对比（合并两现场，主对比：试验组 vs 对照组）
    report.heading('3.2 组别间对比',4)
    report.heading('3.2.1 AE组别对比',5)
    ae_pooled_cum = [m for m in result['metrics'] if m['scope']=='组别' and m['kind']=='AE'
                     and m['category']=='总体' and m['dose']=='累计'
                     and m['status']=='verified' and m['rate'] is not None and m['N']]
    ae_pooled_dose = [m for m in result['metrics'] if m['scope']=='组别' and m['kind']=='AE'
                      and m['category']=='总体' and m['dose']!='累计'
                      and m['status']=='verified' and m['rate'] is not None and m['N']]
    if ae_pooled_cum:
        p1_2m = [m for m in ae_pooled_cum if m['part']=='第一部分' and sae_code(sae_short_group(m)) in {'3A','3B','3C','3D','3E'}]
        p1_test = [m for m in p1_2m if not is_control_group(m)]
        p1_ctrl = [m for m in p1_2m if is_control_group(m)]
        if p1_test and p1_ctrl:
            test_text = '、'.join(f"{sae_short_group(m)}{m['display']}" for m in sorted(p1_test, key=sae_group_key))
            ctrl_text = '、'.join(f"{sae_short_group(m)}{m['display']}" for m in sorted(p1_ctrl, key=sae_group_key))
            report.paragraph(f"两现场合并后，第一部分2月龄试验组累计AE发生率为{test_text}，同龄对照组为{ctrl_text}。")
        else:
            top_ae = max(ae_pooled_cum, key=lambda m: m['rate'])
            low_ae = min(ae_pooled_cum, key=lambda m: m['rate'])
            report.paragraph(f"两现场合并后，各组累计AE发生率介于{sae_short_group(low_ae)}{low_ae['display']}至{sae_short_group(top_ae)}{top_ae['display']}之间。")
        if ae_pooled_dose:
            top_d = max(ae_pooled_dose, key=lambda m: m['rate'])
            report.paragraph(f"分剂次看，单剂次AE发生率最高为{sae_xlabel(top_d).replace(chr(10),' ')}第{top_d['dose']}剂，{top_d['events']}例次、{top_d['n']}人，发生率{top_d['display']}。上述为描述性比较，未作统计检验。")
        if 'ae-group-dose.svg' in charts:
            report.figure('charts/ae-group-dose.svg','各组别各剂次AE发生率（合并现场）')
    else:
        report.paragraph('AE分组数据存在待核对项，本节暂不定稿。')

    report.heading('3.2.2 SAE组别对比',5)
    sae_pooled = [m for m in joined['metrics'] if m['scope']=='组别'
                  and m['status']=='verified' and m['rate'] is not None]
    sae_highlight = None
    if sae_pooled:
        p1_2m_sae = sorted([m for m in sae_pooled if m['part']=='第一部分' and sae_code(sae_short_group(m)) in {'3A','3B','3C','3D','3E'}], key=sae_group_key)
        p1_test_sae = [m for m in p1_2m_sae if not is_control_group(m)]
        p1_ctrl_sae = [m for m in p1_2m_sae if is_control_group(m)]
        if p1_test_sae and p1_ctrl_sae:
            ranked_2m = sorted(p1_2m_sae, key=lambda m: (-m['rate'], sae_group_key(m)))
            list_text = '、'.join(f"{sae_short_group(m)}{m['display']}" for m in ranked_2m)
            max_ctrl = max(p1_ctrl_sae, key=lambda m: m['rate'])
            top_test = max(p1_test_sae, key=lambda m: m['rate'])
            sae_highlight = top_test if top_test['rate'] > max_ctrl['rate'] else ranked_2m[0]
            lead = f"两现场合并后，第一部分2月龄各组SAE发生率为{list_text}。"
            if top_test['rate'] > max_ctrl['rate'] and top_test['n'] >= 3:
                members = [r for r in joined['linked'] if r['identity']['part']==top_test['part']
                           and r['identity'].get('report_group', r['identity']['group'])==top_test['group']]
                rep_ids = {r['_report_base'] for r in members}
                inf_reps = {r['_report_base'] for r in members if str(r['事件不良事件术语SOC编码'])=='10021881'}
                rel_reps = {r['_report_base'] for r in members if re.sub(r'^\d+[.．、]\s*', '', str(r.get('报告者评估结果','')).strip()) in {'可能相关','可能有关','很可能相关','很可能有关','肯定相关','肯定有关','确定相关','确定有关'}}
                rel_desc = '相关性均判为可能无关或无关' if not rel_reps else f"其中{len(rel_reps)}例次判为相关"
                lead += f"{sae_short_group(top_test)}高于同龄各对照组（对照最高为{sae_short_group(max_ctrl)}{max_ctrl['display']}），共{len(rep_ids)}例次、{top_test['n']}人（其中{len(inf_reps)}例次含感染及侵染类诊断，{rel_desc}），建议结合个案病程持续观察。"
            report.paragraph(lead)
            others = sorted([m for m in sae_pooled if m not in p1_2m_sae], key=sae_group_key)
            if others:
                nonzero = [m for m in others if m['n'] > 0]
                zero = [m for m in others if m['n'] == 0]
                parts_txt = []
                if nonzero:
                    parts_txt.append('其余组别中，' + '、'.join(f"{sae_xlabel(m).replace(chr(10),' ')}{m['display']}" for m in nonzero))
                if zero:
                    parts_txt.append('、'.join(sae_xlabel(m).replace('\n',' ') for m in zero) + '未报告SAE')
                report.paragraph('；'.join(parts_txt) + '。上述为描述性比较，未作统计检验。')
        else:
            top_sae = max(sae_pooled, key=lambda m: m['rate'])
            sae_highlight = top_sae
            report.paragraph(f"两现场合并后，各组SAE发生率以{sae_xlabel(top_sae).replace(chr(10),' ')}最高，为{top_sae['events']}例次、{top_sae['n']}人，发生率{top_sae['display']}。上述为描述性比较，未作统计检验。")
        if 'sae-group.svg' in charts:
            report.figure('charts/sae-group.svg','各组SAE发生率（合并现场）')
    else:
        report.paragraph('SAE分组数据存在待核对项，本节暂不定稿。')

    # 3.3 SAE与AESI情况（概况、相关性、发生时间、SOC构成）
    report.heading('3.3 SAE与AESI情况',4)
    counts=source['counts']
    sae_related_reports = []
    if counts['sae_event_count'] is not None and not joined['issues']:
        overall_sae = next((m for m in joined['metrics'] if m['scope']=='全部' and m['status']=='verified'), None)
        rate_txt = f"，SAE发生率{overall_sae['display']}" if overall_sae and overall_sae['display'] else ''
        report.paragraph(f"共报告SAE {counts['sae_event_count']}例次，涉及{counts['distinct_participant_ids']}人，对应{counts['raw_pt_rows']}条PT明细{rate_txt}。个案信息见附表2。")
        by_rep = defaultdict(list)
        for r in joined['linked']:
            by_rep[r['_report_base']].append(r)
        related_terms = {'可能相关','可能有关','很可能相关','很可能有关','肯定相关','肯定有关','确定相关','确定有关'}
        for code, items in sorted(by_rep.items()):
            rel_vals = [re.sub(r'^\d+[.．、]\s*', '', str(r.get('报告者评估结果','')).strip()) for r in items]
            if any(v in related_terms for v in rel_vals):
                first_r = items[0]
                pts = '、'.join(dict.fromkeys(str(r['事件不良事件术语PT']) for r in items))
                interval = str(first_r.get('末次给药至发生反应的间隔时间') or '').strip()
                sae_related_reports.append((first_r['患者参与者编号'], sae_short_group({'group': first_r['identity']['group']}), pts, interval, rel_vals[0]))
        if sae_related_reports:
            detail_rel = '；'.join(
                f"{pid}（{grp}，{pts}" + (f"，接种后{iv}" if iv else '') + f"，{rv}）"
                for pid, grp, pts, iv, rv in sae_related_reports[:5]
            )
            more = f"等{len(sae_related_reports)}例次" if len(sae_related_reports) > 5 else ''
            report.paragraph(f"相关性评估：{len(sae_related_reports)}例次判为与疫苗相关（{detail_rel}{more}），其余{len(by_rep)-len(sae_related_reports)}例次均判为可能无关或无关。")
        else:
            report.paragraph(f"相关性评估：{len(by_rep)}例次SAE均判为可能无关或无关，无相关SAE。")
        within7 = over7 = missing_iv = 0
        for code, items in by_rep.items():
            days = []
            for r in items:
                m_iv = re.fullmatch(r'(\d+)\s*天?', str(r.get('末次给药至发生反应的间隔时间') or '').strip())
                if m_iv:
                    days.append(int(m_iv[1]))
            if not days:
                missing_iv += 1
            elif min(days) <= 7:
                within7 += 1
            else:
                over7 += 1
        iv_txt = f"发生时间分布：距末次接种7天以内{within7}例次，超过7天{over7}例次"
        if missing_iv:
            iv_txt += f"，另有{missing_iv}例次未提供间隔天数"
        report.paragraph(iv_txt + '。')
    else:
        report.paragraph('SAE来源或身份对应存在待核对项，本节暂不定稿。')
    if 'sae-soc.svg' in charts:
        leading=max(source['soc_composition'],key=lambda m:m['pt_rows'])
        report.paragraph(f"SOC构成以{leading['name']}为主，占{leading['fraction']:.2%}（{leading['pt_rows']}/{counts['raw_pt_rows']}条PT明细）。")
        report.figure('charts/sae-soc.svg','SAE的SOC分布')
    aesi=next(m for m in result['metrics'] if m['scope']=='全部' and m['kind']=='AESI' and m['dose']=='累计' and m['category']=='总体')
    if aesi['status']=='verified':
        report.paragraph(f"通用AE表中AESI标记为“是”的事件共{aesi['events']}例次，涉及{aesi['n']}人。")
    else:
        report.paragraph('AESI标记存在缺失或待核对项，暂不判断是否发生。')

    # 3.4 3级及以上不良事件情况
    report.heading('3.4 3级及以上不良事件情况',4)
    grade=next(m for m in result['metrics'] if m['scope']=='全部' and m['kind']=='≥3级AE' and m['dose']=='累计' and m['category']=='总体')
    if grade['status']=='verified':
        report.paragraph(f"共记录≥3级AE {grade['events']}例次，涉及{grade['n']}人。")
    ages = {a:set() for a in ['6岁','18~24月龄','2月龄','3月龄']}
    unknown=[]
    for person in result['identities']:
        age=person['group'].split('：')[-1].split('（')[0].strip()
        if age in ages: ages[age].add(tuple(person['subject']))
        else: unknown.append(person)
    doses=sorted({m['dose'] for m in result['metrics'] if m['dose']!='累计'},key=int)
    age_rows=[]
    age_evidence=[]
    blocked=bool(unknown) or any(i['code'] in {'identity','vaccination','grade','dose'} for i in result['issues'])
    for age,members in ages.items():
        values=[]
        for dose in doses:
            denominator={subject(r) for r in result['source_records']['vaccination'] if r['是否完成接种']=='是' and r['剂次']==dose} & members
            events=[r for r in result['ae_events'] if subject(r) in members and r['发生剂次']==dose and r['严重程度'] in {'3级','4级','5级'}]
            m=metric(events,denominator,blocked)
            age_evidence.append(dict(age=age,dose=dose,**m))
            values.append(m['display'] if m['status']=='verified' and denominator else '—')
        if members: age_rows.append([age]+values)
    report.table(['年龄层']+[f'第{d}剂' for d in doses],age_rows)
    valid_age = [r for r in age_evidence if r['status']=='verified' and r['N']]
    top_age_cell = max(valid_age, key=lambda r: Fraction(r['n'], r['N'])) if valid_age else None
    if top_age_cell:
        frac = Fraction(top_age_cell['n'], top_age_cell['N'])
        if frac > Fraction(15, 100):
            thresh_note = '，已超过大于15%的暂停阈值，须立即核查'
        elif frac >= Fraction(12, 100):
            thresh_note = '，接近大于15%的暂停阈值，需持续关注'
        else:
            thresh_note = '，均低于大于15%的暂停阈值'
        report.paragraph(f"各年龄层分剂次发生率最高为{top_age_cell['age']}第{top_age_cell['dose']}剂（{top_age_cell['display']}）{thresh_note}。同年龄层合并两研究部分及现场，“—”表示无可计算的发生率。")
    else:
        report.paragraph('同年龄层合并两研究部分及现场，分母为该剂实际接种人数；“—”表示无可计算的发生率，不表示零。')
    dump(out/'age-grade-evidence.json',{'metrics':age_evidence,'unmapped_groups':unknown})
    status, reason = age_pause(age_evidence, blocked)
    serious_status, serious_evidence = serious_pause(result,source,joined)
    local_status, local_evidence = local_reaction_pause(result)
    dump(out/'pause-status.json', {'IDMC建议':{'status':'✅ 未触发' if not prose.get('idmc') else ''},
         '每个年龄层15%以上':{'status':status,'evidence':reason},
         '出现1例确定与疫苗接种相关':{'status':serious_status,'evidence':serious_evidence},
         '10%以上受试者接种后接种部位':{'status':local_status,'evidence':local_evidence}})
    g3_top_group = None
    for name in charts:
        if name.startswith('grade3-'):
            report.figure('charts/'+name,'3级及以上不良事件的事件构成' if 'symptoms' in name else '各组3级及以上不良事件发生率')
            if name=='grade3-symptoms.svg':
                from current_charts import grade_symptoms
                _, symptoms = grade_symptoms(result)
                highest = symptoms[0]['value']
                leaders = [r for r in symptoms if r['value']==highest]
                if len(leaders)==1:
                    leader=leaders[0]
                    report.paragraph(f"例次最多的是{leader['label']}（{leader['category']}），{leader['value']}例次，涉及{leader['people']}人。")
                else:
                    report.paragraph(f"出现例次最多的术语共{len(leaders)}项，各{highest}例次。")
            elif 'combo' in name:
                g3_groups = [m for m in result['metrics'] if m['scope']=='组别' and m['dose']=='累计'
                             and m['kind']=='≥3级AE' and m['category']=='总体'
                             and m['status']=='verified' and m['rate'] is not None]
                if g3_groups:
                    top_g3 = max(g3_groups, key=lambda m: m['rate'])
                    low_g3 = min(g3_groups, key=lambda m: m['rate'])
                    g3_top_group = top_g3
                    echo = f"，与3.2.2节SAE发生率趋势一致" if sae_highlight and top_g3['group']==sae_highlight['group'] else ''
                    report.paragraph(f"分组看，≥3级AE发生率以{group_label(top_g3['group'])}最高（{top_g3['display']}），{group_label(low_g3['group'])}最低（{low_g3['display']}）{echo}。")

    # 3.5 不良反应剂次间对比
    ar=[m for m in result['metrics'] if m['scope']=='组别' and m['kind']=='AR'
        and m['category']=='症状' and m['dose']!='累计' and m['N']]
    ar_sections=[]
    for part,number in [('第一部分',3),('第二部分',4)]:
        selected=[m for m in ar if m['part']==part and (part=='第二部分' or m['group'].startswith(('3A组','3B组','3C组','3D组','3E组')))]
        if any(m['events'] for m in selected):
            ar_sections.append((part,number,selected))
    report.heading('3.5 不良反应剂次间对比',4)
    for part,number in [('第一部分',3),('第二部分',4)]:
        report.heading(f'3.5.{number-2} {part}（2月龄）',5)
        selected=next((rows for _,n,rows in ar_sections if n==number),[])
        if selected:
            by_series={}
            for m in selected:
                if m['status']=='verified' and m['rate'] is not None:
                    by_series.setdefault((m['group'],m['name']),[]).append(m)
            # 优先识别连续多剂上升趋势（≥3剂且逐剂递增，末剂n>=2）
            monotonic = []
            for series in by_series.values():
                series.sort(key=lambda m: int(m['dose']))
                if len(series) >= 3 and all(series[k]['rate'] < series[k+1]['rate'] for k in range(len(series)-1)) and series[-1]['n'] >= 2:
                    monotonic.append((series[-1]['rate'], series))
            if monotonic:
                _, best_series = max(monotonic, key=lambda item: (not is_control_group(item[1][0]), item[0]))
                seq_txt = ' → '.join(f"第{m['dose']}剂{m['display']}" for m in best_series)
                report.paragraph(f"{group_label(best_series[0]['group'])}的{best_series[0]['name']}呈连续多剂上升趋势：{seq_txt}。")
                ctx = ar_context(result, best_series[-2], best_series[-1])
                if ctx:
                    report.paragraph(ctx)
            else:
                changes=[]
                for series in by_series.values():
                    series.sort(key=lambda m:int(m['dose']))
                    changes.extend((b['rate']-a['rate'],a,b) for a,b in zip(series,series[1:])
                                   if int(b['dose'])==int(a['dose'])+1 and b['rate']>a['rate'] and b['n']>=2)
                if changes:
                    delta,a,b=max(changes,key=lambda item:item[0])
                    report.paragraph(f"{group_label(b['group'])}的{b['name']}发生率由第{a['dose']}剂的{a['display']}升至第{b['dose']}剂的{b['display']}，相差{delta*100:.1f}个百分点。")
                    ctx = ar_context(result,a,b)
                    if ctx:
                        report.paragraph(ctx)
            if part=='第二部分' and not result.get('treatment_map_source'):
                report.paragraph('第二部分按盲态实际组别汇总，待获得揭盲清单后可分别核对CTRL和安慰剂组。')
            report.paragraph(f'分剂次发生率见附表{number}。')
    if prose.get('dose_ar'): report.paragraph(prose['dose_ar'])

    # 3.6 现场间对比（仅比两现场均有接种的共同组别；AE与SAE成对呈现，聚焦数据一致性与记录完整性）
    report.heading('3.6 现场间对比',4)
    ae_site_groups=[m for m in result['metrics'] if m['scope']=='现场组别' and m['kind']=='AE'
                    and m['category']=='总体' and m['dose']!='累计'
                    and m['status']=='verified' and m['rate'] is not None and m['N']]
    ae_sites=sorted({m['site'] for m in ae_site_groups})
    common_site_table_rows = []
    common_group_names = []
    consistent_site_note = ''
    if len(ae_sites)==2:
        first,second=ae_sites
        common_pairs = sorted(
            {(m['part'], m['group']) for m in ae_site_groups if m['site']==first} &
            {(m['part'], m['group']) for m in ae_site_groups if m['site']==second},
            key=lambda pg: sae_group_key({'part': pg[0], 'group': pg[1]}))
        common_group_names = [sae_short_group({'part': p, 'group': g}) for p, g in common_pairs]
        if common_pairs:
            # 3.6.1 AE现场对比（共同组别重新按人去重）
            report.heading('3.6.1 AE现场对比',5)
            common_pair_set = set(common_pairs)
            vacc_set = {subject(r) for r in result['source_records']['vaccination'] if r['是否完成接种']=='是'}
            site_members = {
                s: {tuple(i['subject']) for i in result['identities']
                    if i['site']==s and (i['part'], i.get('report_group', i['group'])) in common_pair_set} & vacc_set
                for s in ae_sites
            }
            pooled_members = site_members[first] | site_members[second]
            cat_filters = [
                ('总体', lambda e: True),
                ('征集性局部', lambda e: e['_category']=='征集性局部'),
                ('征集性全身', lambda e: e['_category']=='征集性全身'),
                ('非征集性', lambda e: e['_category']=='非征集性'),
            ]
            cat_blocked = any(i['code'] in {'identity','vaccination','category'} for i in result['issues'])
            common_cat_metrics = {}
            for cat_label, pred in cat_filters:
                row = [cat_label]
                for s in ae_sites:
                    evs = [e for e in result['ae_events'] if subject(e) in site_members[s] and pred(e)]
                    ms = metric(evs, site_members[s], cat_blocked)
                    common_cat_metrics[(s, cat_label)] = ms
                    row.extend([ms['events'], ms['n'], ms['display']] if ms['status']=='verified' else ['','','待核对'])
                evs_all = [e for e in result['ae_events'] if subject(e) in pooled_members and pred(e)]
                m_all = metric(evs_all, pooled_members, cat_blocked)
                row.append(m_all['display'] if m_all['status']=='verified' and m_all['rate'] is not None else '待核对')
                common_site_table_rows.append(row)
            span_label = '、'.join(common_group_names)
            report.paragraph(f"为消除两现场组别构成差异的影响，本节仅纳入两现场均有接种的共同组别（{span_label}）进行AE对比（同口径明细见附表5）。")
            report.table(['AE类别']+[s+lbl for s in ae_sites for lbl in ['例次','人数','发生率']]+['共同组别合计发生率'], common_site_table_rows)
            if 'ae-site-compare.svg' in charts:
                report.figure('charts/ae-site-compare.svg','两现场同组别同剂次AE发生率对比')
            lookup={(m['site'],sae_short_group(m),m['dose']):m for m in ae_site_groups}
            consistent_groups = []
            for grp in common_group_names:
                doses_g = sorted({m['dose'] for m in ae_site_groups if sae_short_group(m)==grp}, key=int)
                pairs_g = [(d, lookup[(first,grp,d)], lookup[(second,grp,d)]) for d in doses_g
                           if (first,grp,d) in lookup and (second,grp,d) in lookup]
                if len(pairs_g) >= 2:
                    diffs_g = [(a['rate']-b['rate'])*100 for _,a,b in pairs_g]
                    if all(d >= 5 for d in diffs_g) or all(d <= -5 for d in diffs_g):
                        leader = first if diffs_g[0] > 0 else second
                        consistent_groups.append(f"{grp}全部{len(pairs_g)}个剂次均以{leader}较高（相差{min(abs(d) for d in diffs_g):.1f}—{max(abs(d) for d in diffs_g):.1f}个百分点）")
            notes_361 = []
            if consistent_groups:
                notes_361.append('分剂次看，' + '；'.join(consistent_groups) + '。')
            m_unsol_1 = common_cat_metrics.get((first, '非征集性'))
            m_unsol_2 = common_cat_metrics.get((second, '非征集性'))
            if m_unsol_1 and m_unsol_2 and m_unsol_1['status']=='verified' and m_unsol_2['status']=='verified' and m_unsol_1['rate'] is not None and m_unsol_2['rate'] is not None:
                if abs(m_unsol_1['rate'] - m_unsol_2['rate']) >= 0.08:
                    notes_361.append(f"共同组别非征集性AE发生率为{first}{m_unsol_1['display']}、{second}{m_unsol_2['display']}，差异较明显。")
            notes_361.append('现场间差异应结合2.1.1节AE漏记等问题，作为数据质量与记录完整性核查线索由CRA跟进，不作安全性优劣结论。')
            consistent_site_note = ''.join(notes_361)
            report.paragraph(consistent_site_note)
            if prose.get('site_ae'): report.paragraph(prose['site_ae'])

            # 3.6.2 SAE现场对比（共同组别）
            report.heading('3.6.2 SAE现场对比',5)
            site_group_sae = [m for m in joined['metrics'] if m['scope']=='现场组别'
                              and m['status']=='verified' and m['rate'] is not None]
            sae_lookup = {(m['site'], sae_short_group(m)): m for m in site_group_sae}
            common_sae = [g for g in common_group_names if (first, g) in sae_lookup and (second, g) in sae_lookup]
            if common_sae:
                if 'sae-site-compare.svg' in charts:
                    report.figure('charts/sae-site-compare.svg','两现场同组别SAE发生率对比')
                sae_diffs = []
                for g in common_sae:
                    a, b = sae_lookup[(first, g)], sae_lookup[(second, g)]
                    if abs(a['n'] - b['n']) >= 2 or abs(a['rate'] - b['rate']) >= 0.10:
                        sae_diffs.append(f"{g}（{first}{a['display']}对{second}{b['display']}）")
                if sae_diffs:
                    report.paragraph(f"两现场共同组别SAE发生率差异较明显的组别为{'、'.join(sae_diffs)}；单现场每组样本量较小，上述为描述性比较，未作统计检验。")
                else:
                    report.paragraph('两现场共同组别SAE发生率未见明显差异；单现场每组样本量较小，上述为描述性比较，未作统计检验。')
            else:
                report.paragraph('两现场无共同组别SAE可对比数据。')
    else:
        report.paragraph('本批仅含单一现场，无跨现场对比内容。')

    report.heading('4. IDMC建议',3)
    if prose.get('idmc'): report.paragraph(prose['idmc'])
    report.heading('四、安全性分析与评估')
    report.heading('1. 潜在安全性信号识别',3)
    if prose.get('safety_signal'):
        report.paragraph(prose['safety_signal'])
    report.heading('1.1 本次新发现潜在信号情况',4)
    from expected_ranges import signal_at_upper_limit
    from symptom_tables import symptom_tables
    pooled=symptom_tables(result,expected)
    def is_ctrl_scope(scope):
        return scope['label'].startswith(('3C','3D','CTRL')) or '对照' in scope['label']
    ctrl_flagged_names = {
        i['name'] for scope in pooled if is_ctrl_scope(scope)
        for i in scope['rows'] if signal_at_upper_limit(i['ar'], i['expected']) == '是'
    }
    test_only_lines, shared_lines, ctrl_lines = [], [], []
    for scope in pooled:
        flagged=[i for i in scope['rows'] if signal_at_upper_limit(i['ar'],i['expected'])=='是']
        if not flagged:
            continue
        if is_ctrl_scope(scope):
            details='、'.join(f"{i['name']}{i['ar']['display']}" for i in flagged)
            ctrl_lines.append(f"{scope['label']}：{details}")
        else:
            only = [i for i in flagged if i['name'] not in ctrl_flagged_names]
            both = [i for i in flagged if i['name'] in ctrl_flagged_names]
            if only:
                only_txt = '、'.join(f"{i['name']}{i['ar']['display']}" for i in only)
                test_only_lines.append(f"{scope['label']}：{only_txt}")
            if both:
                both_txt = '、'.join(f"{i['name']}{i['ar']['display']}" for i in both)
                shared_lines.append(f"{scope['label']}：{both_txt}")
    if test_only_lines:
        report.paragraph('（1）超出预期上限且同期对照组未超出的AR（需重点核实，详见附表）：' + '；'.join(test_only_lines) + '。')
    if shared_lines:
        report.paragraph('（2）超出预期上限但同期对照组同样超出的AR（提示预期参考范围可能低于本人群背景率，需医学评估是否调整参考依据）：' + '；'.join(shared_lines) + '。')
    if ctrl_lines:
        report.paragraph('同期对照组超出预期上限的AR：' + '；'.join(ctrl_lines) + '。')
    if test_only_lines or shared_lines or ctrl_lines:
        report.paragraph('以上为按预期上限筛查的潜在信号，需结合既往信号及个案核实是否属于新增。')
    report.heading('1.2 既往识别的潜在安全性信号情况',4)
    report.paragraph('待依据经审核的历史资料补充。')
    report.heading('2. 医学监查发现问题',3)
    report.heading('2.1 本次监查发现问题',4)
    for number,title in enumerate(('不良事件','合并疫苗','合并用药'),1):
        report.heading(f'2.1.{number} {title}',5)
        selected = [q for q in questions or [] if q['section'] == title]
        for i,question in enumerate(selected,1):
            report.paragraph(f"{i}. {question['description']}")
    report.heading('2.2 既往遗留问题',4)
    report.heading('五、总结')
    if prose.get('conclusion'):
        report.paragraph(prose['conclusion'])
    else:
        summary_items = []
        # 1. 主要安全性观察
        obs_parts = []
        if status == '✅ 未触发' and serious_status == '✅ 未触发' and local_status == '✅ 未触发':
            obs_parts.append('本批四项暂停/提前终止标准均未触发')
        elif '已触发' in {status, serious_status, local_status}:
            obs_parts.append('本批存在已触发暂停标准的项目，须立即核查')
        if top_age_cell and Fraction(top_age_cell['n'], top_age_cell['N']) >= Fraction(12, 100):
            obs_parts.append(f"≥3级AE最高为{top_age_cell['age']}第{top_age_cell['dose']}剂（{top_age_cell['display']}），接近大于15%的暂停阈值")
        if counts['sae_event_count'] is not None and not joined['issues']:
            obs_parts.append(f"共报告SAE {counts['sae_event_count']}例次（{counts['distinct_participant_ids']}人），其中{len(sae_related_reports)}例次判为相关")
        if sae_highlight:
            obs_parts.append(f"合并现场后SAE发生率以{sae_xlabel(sae_highlight).replace(chr(10),' ')}最高（{sae_highlight['display']}）")
        if obs_parts:
            summary_items.append('1. 主要安全性观察：' + '；'.join(obs_parts) + '。')
        # 2. 现场一致性与数据质量
        dq_parts = []
        if questions:
            dq_parts.append(f"本轮共记录{len(questions)}条监查问题（详见第四部分第2节）")
        if common_group_names and len(ae_sites) == 2:
            dq_parts.append(f"共同组别（{'、'.join(common_group_names)}）在{ae_sites[0]}与{ae_sites[1]}间存在AE发生率差异，提示需核查现场收集与记录完整性")
        if dq_parts:
            summary_items.append('2. 数据质量与现场一致性：' + '；'.join(dq_parts) + '。')
        # 3. 后续跟进事项
        follow_parts = []
        if questions:
            follow_parts.append('请PM协调CRA及研究现场逐条核对监查问题原记录并反馈')
        if test_only_lines or shared_lines:
            follow_parts.append('请医学团队结合同期对照组及个案病程复核超预期上限AR并评估参考范围适用性')
        if sae_highlight:
            follow_parts.append(f"持续关注{sae_xlabel(sae_highlight).replace(chr(10),' ')}SAE及接近暂停阈值年龄层的后续进展")
        if follow_parts:
            summary_items.append(f"{len(summary_items)+1}. 后续跟进事项：" + '；'.join(follow_parts) + '。')
        for item in summary_items:
            report.paragraph(item)
    report.heading('六、附表')
    report.heading('附表1　接种进度',3)
    dose_labels={'1':'第一剂','2':'第二剂','3':'第三剂','4':'加强针'}
    shown_doses=sorted({'1','2','3','4',*(r['dose'] for r in progress['rows'])},key=int)
    plans={}
    for p in result['plans']:
        if len(p['groups'])==1:
            group=p['groups'][0]
            plans[group]=plans.get(group,0)+p['planned']
    def progress_cell(records, dose):
        selected = [r for r in records if r['dose']==dose]
        if selected and all(r['status']=='not_applicable' for r in selected):
            return 'N/A'
        applicable = [r for r in selected if r['status']!='not_applicable']
        if not applicable or any(r['status']!='verified' for r in applicable):
            return '待核对'
        n = sum(r['n'] for r in applicable)
        N = sum(r['N'] for r in applicable)
        return f'{n/N:.1%}（{n}/{N}）' if N else '无应接种人员'
    progress_table=[]
    for group in sorted({r['group'] for r in progress['rows']}):
        records=[r for r in progress['rows'] if r['group']==group]
        notes=[]
        for dose in shown_doses:
            excluded=sum(len(r['excluded_ids']) for r in records if r['dose']==dose)
            if excluded:
                notes.append(f'第{dose}剂前累计脱落扣除{excluded}人')
        progress_table.append([group,plans.get(group,'待核对'),*[progress_cell(records,d) for d in shown_doses],
                               '。'.join(notes) or '—'])
    counts=progress['dropout_counts']
    before = f"{counts['before_first']}人首剂前退出" if counts['before_first'] is not None else '首剂前退出人数待核对'
    total = f"脱落{counts['total']}人（含首剂前退出）" if counts['total'] is not None else '脱落总人数待核对'
    progress_table.append(['总计',sum(plans.values()) if plans else '待核对',
                           *[progress_cell(progress['rows'],d) for d in shown_doses],f'{before}；{total}'])
    report.table(['分组','计划接种人数',*[dose_labels.get(d,f'第{d}剂') for d in shown_doses],'备注'],progress_table)
    report.paragraph('首剂应接种人数为入组人数扣除首剂前退出人数，后续逐剂扣除该剂之前已脱落人数。N/A表示方案不适用，0%表示该剂适用且已接种人数为零。')
    report.heading('附表2　SAE列表',3)
    report.table(['随机号','年龄组别','事件名称（PT）','开始日期','结束日期','严重性标准','转归','发生剂次','距末次接种间隔/天','相关性'],[
        [r['患者参与者编号'],r['identity']['group'],r['事件不良事件术语PT'],r['事件发生时间'],
         r['事件结束时间'],r['事件严重性标准'],r['事件转归'],sae_dose(r,result['source_records']['vaccination']),r['末次给药至发生反应的间隔时间'],r['报告者评估结果']]
        for r in sorted(joined['linked'],key=lambda r:(r['患者参与者编号'],r['事件发生时间'],r['_row']))])
    report.paragraph('同报告多个PT分行保留，事件数按报告编码去重；空白表示原字段未提供。')
    for part,number in [('第一部分',3),('第二部分',4)]:
        report.heading(f'附表{number}　{part}2月龄组疫苗剂次间不良反应对比',3)
        selected=next((rows for _,n,rows in ar_sections if n==number),[])
        if not selected:
            continue
        columns=sorted({(m['group'],m['dose']) for m in selected},key=lambda x:(x[0],int(x[1])))
        lookup={(m['group'],m['dose'],m['name']):m for m in selected}
        names=sorted({m['name'] for m in selected if m['events']})
        ar_labels={'3A组':'3A低剂量试验制剂','3B组':'3B高剂量试验制剂','3C组':'3C 对照甲（对照）','3D组':'3D 对照乙（对照）','3E组':'3E CTRL（对照）'}
        short=lambda group: group_label(group).split(' · ')[0]
        headers=['不良反应']+[f"{ar_labels.get(short(group),short(group))} 第{dose}剂" for group,dose in columns]
        def ar_rate(group,dose,name):
            m=lookup.get((group,dose,name))
            if not m or m['status']!='verified' or m['rate'] is None:
                return ''
            return '—' if m['n']==0 else f"{m['rate']:.1%}"
        report.table(headers,[[name]+[ar_rate(group,dose,name) for group,dose in columns] for name in names])
        report.paragraph('“—”为0%，空白表示暂无可计算的发生率。')
    report.heading('附表5　不同现场共同组别AE情况对比',3)
    if len(ae_sites)==2 and common_site_table_rows:
        report.table(['AE类别']+[site+label for site in ae_sites for label in ['例次','人数','发生率']]+['共同组别合计发生率'], common_site_table_rows)
        report.paragraph(f"仅纳入两现场均有接种的共同组别（{'、'.join(common_group_names)}）重新按人去重计算；共同组别合计发生率为两现场共同组别AE去重人数除以至少完成1剂接种的去重人数。")
    if expected:
        note='CTRL已按明确清单纳入第二部分CTRL受试者，NS单列。' if result.get('treatment_map_source') else 'CTRL合并范围为3E＋3月龄，第二部分按实际组别单列。'
        report.paragraph('预期频率以本次提供的参考范围为准，缺少依据时标为不适用。各合并组均按名单重算人数和分母。'+note+'不沿用历史信号判断。')
    dump(out/'symptom-table-evidence.json',pooled)
    def appendix_order(scope):
        label=scope['label']
        return next((i for i,prefix in enumerate(('1A','试验制剂低','试验制剂高','3C','3D','CTRL')) if label.startswith(prefix)),6)
    for number,scope in enumerate(sorted(pooled,key=appendix_order),6):
        rows=[]
        def has_reference(value):
            return not any(word in value for word in ['待','未覆盖','未列','未提供','冲突'])
        for item in scope['rows']:
            ae,ar=item['ae'],item['ar']
            row=[len(rows)+1,item['name'],ae['n'] if ae['status']=='verified' else '',ar['n'] if ar['status']=='verified' else '',ar['display'] if ar['status']=='verified' else '',item['expected'] if has_reference(item['expected']) else '',signal_at_upper_limit(ar,item['expected']),item['grades']]
            rows.append(row)
        report.heading(f"附表{number}　{scope['label']} AE发生率及预期对比情况",3)
        report.table(['序号','不良事件','报告例数','有关报告例数','AR发生率（n/N）','预期报告率范围','是否为潜在信号','严重程度'],rows)
    report.paragraph('AR发生率为有关AR人数/本组至少接种1剂人数。以未四舍五入的比例比较，达到预期上限标为“是”。无可用范围、缺分母或缺分子时，两列均写“不适用”。')
    report.save(out)
