"""Deterministic, source-backed SVG figures for the current report."""
import json
import math
from collections import defaultdict
from xml.sax.saxutils import escape


def group_label(group):
    # Show source group code and age; complete treatment names remain in tables/evidence.
    return group.split('（')[0].strip().replace('：', ' · ')


GRADE_COLORS = {'局部':'#2f6eb2', '感染':'#e5ae36', '全身':'#80b4df', '其他':'#c6cbd2'}


def grade_symptoms(result):
    import re
    from analyze import subject

    if any(i['code'] in {'identity','grade','name'} for i in result['issues']):
        return [], []
    events = [e for e in result['ae_events'] if e['严重程度'] in {'3级','4级','5级'}]
    grouped = defaultdict(list)
    for event in events:
        name = event['_name']
        classification = event.get('_chart_category')
        if not classification:
            if event['_category'] == '征集性局部':
                classification = '局部'
            elif re.search(r'感染|肺炎|支气管炎|咽炎|咽峡炎|中耳炎|流行性感冒', name):
                classification = '感染'
            elif event['_category'] == '征集性全身' or name in {'发热','皮疹','腹泻','呕吐','恶心','头痛','寒战','咳嗽','流涕','鼻塞'}:
                classification = '全身'
            else:
                classification = '其他'
        grouped[name, classification].append(event)
    rows = [dict(label=name, category=category, color=GRADE_COLORS[category], value=len(items),
                 display=f"{len(items)}例次 / {len({subject(e) for e in items})}人",
                 people=len({subject(e) for e in items}), evidence=[e['_source'] for e in items])
            for (name,category),items in sorted(grouped.items(),key=lambda x:(-len(x[1]),x[0]))]
    return events, rows


def soc_pie(path, rows, total, test):
    colors = ('#376eac','#df884c','#5b9c87','#7d72a8','#bd9e50','#5e8799','#a5718c')
    height = max(580, 155 + 54 * len(rows))
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="{height}">',
           '<rect width="100%" height="100%" fill="white"/>',
           '<g font-family="Microsoft YaHei, sans-serif" fill="#172e42">',
           '<text x="40" y="51" font-size="27" font-weight="bold">SAE诊断的SOC构成</text>',
           f'<text x="40" y="85" font-size="18">分母为{total}条PT明细</text>']
    if test:
        svg.append('<text x="1240" y="85" text-anchor="end" fill="#98602c">测试数据组合</text>')
    angle = -math.pi / 2
    for i, row in enumerate(rows):
        color = colors[i % len(colors)]
        end = angle + 2 * math.pi * row['value'] / 100
        x1, y1 = 279 + 179*math.cos(angle), 327 + 179*math.sin(angle)
        x2, y2 = 279 + 179*math.cos(end), 327 + 179*math.sin(end)
        if row['value'] >= 100:
            svg.append(f'<circle cx="279" cy="327" r="179" fill="{color}"/>')
        else:
            svg.append(f'<path d="M279 327 L{x1:.2f} {y1:.2f} A179 179 0 {int(end-angle>math.pi)} 1 {x2:.2f} {y2:.2f} Z" fill="{color}" stroke="white" stroke-width="2"/>')
        angle = end
        y = 148 + i * 54
        svg.extend([f'<rect x="520" y="{y-17}" width="20" height="20" fill="{color}"/>',
                    f'<text x="552" y="{y}" font-size="18">{escape(row["label"])}</text>',
                    f'<text x="1220" y="{y}" font-size="18" text-anchor="end">{escape(row["display"])}</text>'])
    svg.append('</g></svg>')
    path.write_text('\n'.join(svg), encoding='utf-8')
    path.with_suffix('.json').write_text(json.dumps({'rows': rows, 'total_pt': total, 'test_only': test}, ensure_ascii=False), encoding='utf-8')


def site_bars(path, title, sites, categories, lookup, test):
    if not all((category, site) in lookup for category in categories for site in sites):
        return False
    colors = ('#3c6da8', '#e99655', '#579685', '#8275b4')
    labels = ('总体AE','局部AE','全身AE','非征集性AE')
    base, top = 480, 140
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="600">',
           '<rect width="100%" height="100%" fill="white"/>',
           '<g font-family="Microsoft YaHei, sans-serif" fill="#172e42">',
           f'<text x="38" y="50" font-size="27" font-weight="bold">{escape(title)}</text>',
           '<text x="38" y="85" font-size="17">同一范围内按受试者去重；图内只标百分比，例次、人数和n/N见正文及附表5。</text>']
    if test:
        svg.append('<text x="1240" y="52" text-anchor="end" fill="#98602c">测试数据组合</text>')
    for i, site in enumerate(sites):
        x = 80 + 130*i
        svg.append(f'<rect x="{x}" y="103" width="18" height="18" fill="{colors[i%len(colors)]}"/><text x="{x+27}" y="118" font-size="17">{escape(site)}</text>')
    for tick in range(5):
        y = base - (base-top)*tick/4
        svg.append(f'<line x1="78" x2="1234" y1="{y}" y2="{y}" stroke="#dfe6ef"/><text x="65" y="{y+5}" text-anchor="end" font-size="16">{25*tick}%</text>')
    rows = []
    bar_width = min(85, 220/len(sites))
    for i, (category, label) in enumerate(zip(categories, labels)):
        center = 216 + 290*i
        svg.append(f'<text x="{center}" y="551" font-size="19" text-anchor="middle">{label}</text>')
        for j, site in enumerate(sites):
            m = lookup[category, site]
            x = center + (j-len(sites)/2)*bar_width
            y = base-(base-top)*m['rate']
            svg.extend([f'<rect x="{x}" y="{y}" width="{bar_width-2}" height="{base-y}" fill="{colors[j%len(colors)]}"/>',
                        f'<text x="{x+bar_width/2}" y="{y-8}" text-anchor="middle" font-size="17">{m["rate"]:.1%}</text>'])
            rows.append(dict(label=f'{label} · {site}', value=m['rate']*100, evidence=m['id']))
    svg.append('</g></svg>')
    path.write_text('\n'.join(svg), encoding='utf-8')
    path.with_suffix('.json').write_text(json.dumps({'rows': rows, 'test_only': test}, ensure_ascii=False), encoding='utf-8')
    return True


def bars(path, title, subtitle, rows, percent=False, test=False):
    """rows: label, numeric value, display annotation, evidence reference."""
    width, left, plot, top, step = 1280, 340, 670, 144, 57
    height = top + max(1,len(rows))*step + 80
    maximum = 100 if percent else max(1,math.ceil(max([r['value'] for r in rows]+[1])/4))*4
    chunks = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
              '<rect width="100%" height="100%" fill="white"/>',
              '<g font-family="Microsoft YaHei, Noto Sans CJK SC, sans-serif" fill="#172e42">',
              f'<text x="40" y="48" font-size="26" font-weight="bold">{escape(title)}</text>',
              f'<text x="40" y="82" font-size="17" fill="#536779">{escape(subtitle)}</text>']
    if test:
        chunks += ['<text x="1240" y="112" text-anchor="end" font-size="16" fill="#98602c">测试数据组合 · 不用于正式医学结论</text>']
    for i in range(5):
        value = maximum*i/4
        x = left+plot*i/4
        chunks += [f'<line x1="{x}" x2="{x}" y1="{top-10}" y2="{top+len(rows)*step-12}" stroke="#e2e8ee"/>',
                   f'<text x="{x}" y="{height-42}" text-anchor="middle" font-size="16">{value:.0f}{"%" if percent else ""}</text>']
    for i,row in enumerate(rows):
        y = top+i*step
        label = row['label']
        # Preserve complete labels, wrapping rather than shrinking font size.
        lines = [label[k:k+18] for k in range(0,len(label),18)]
        for j,line in enumerate(lines):
            chunks += [f'<text x="{left-20}" y="{y+27+(j-(len(lines)-1)/2)*17}" text-anchor="end" font-size="16">{escape(line)}</text>']
        chunks += [f'<rect x="{left}" y="{y+5}" width="{row["value"]/maximum*plot:.3f}" height="32" fill="{row.get('color','#28789c')}"/>',
                   f'<text x="{left+plot+22}" y="{y+28}" font-size="19">{escape(row["display"])}</text>']
    if any('category' in r for r in rows):
        for i,(category,color) in enumerate(GRADE_COLORS.items()):
            x = left + i*130
            chunks.extend([f'<rect x="{x}" y="{height-27}" width="24" height="13" fill="{color}"/>',
                           f'<text x="{x+32}" y="{height-15}" font-size="16">{category}</text>'])
    chunks += ['</g></svg>']
    path.write_text('\n'.join(chunks),encoding='utf-8')
    path.with_suffix('.json').write_text(json.dumps({'title':title,'subtitle':subtitle,
         'test_only':test,'axis_min':0,'axis_max':maximum,'rows':rows},ensure_ascii=False,indent=2),encoding='utf-8')


def paired_grade(path, part, selected, test):
    count_max=max(1,math.ceil(max(m['events'] for m in selected)/4))*4
    height=220+len(selected)*65
    svg=[f'<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="{height}" viewBox="0 0 1280 {height}">',
         '<rect width="100%" height="100%" fill="white"/>',
         '<g font-family="Microsoft YaHei, Noto Sans CJK SC, sans-serif" fill="#172e42">',
         f'<text x="36" y="44" font-size="26" font-weight="bold">{escape(part)}：≥3级AE</text>',
         '<text x="36" y="78" font-size="17" fill="#536779">例次与发生率分开计量；同一组在两面板中保持同一行</text>',
         '<text x="300" y="135" font-size="20">事件次数（例次）</text>',
         '<text x="760" y="135" font-size="20">发生人数 / 接种人数（%）</text>']
    if test: svg.append('<text x="1240" y="108" text-anchor="end" font-size="16" fill="#98602c">测试数据组合 · 不用于正式医学结论</text>')
    for left,maximum,percent in [(300,count_max,False),(760,100,True)]:
        for tick in range(5):
            x=left+tick*65
            svg.extend([f'<line x1="{x}" x2="{x}" y1="155" y2="{height-60}" stroke="#e2e8ee"/>',
                        f'<text x="{x}" y="{height-26}" text-anchor="middle" font-size="16">{maximum*tick/4:.0f}{"%" if percent else ""}</text>'])
    rows=[]
    for i,m in enumerate(selected):
        y=167+i*65
        label=group_label(m['group'])
        svg.extend([f'<text x="280" y="{y+22}" text-anchor="end" font-size="19">{escape(label)}</text>',
          f'<rect x="300" y="{y}" width="{m["events"]/count_max*260:.3f}" height="30" fill="#28789c"/>',
          f'<text x="580" y="{y+22}" font-size="19">{m["events"]}例次</text>',
          f'<rect x="760" y="{y}" width="{m["rate"]*260:.3f}" height="30" fill="#28789c"/>',
          f'<text x="1040" y="{y+22}" font-size="19">{m["n"]}/{m["N"]} · {m["rate"]:.1%}</text>'])
        rows.append(dict(label=label,full_label=m['group'],value=m['events'],rate_percent=m['rate']*100,n=m['n'],N=m['N'],evidence=m['id']))
    svg.append('</g></svg>')
    path.write_text('\n'.join(svg),encoding='utf-8')
    path.with_suffix('.json').write_text(json.dumps(dict(chart_type='paired_grade',rows=rows,count_max=count_max,rate_max=100,test_only=test),ensure_ascii=False,indent=2),encoding='utf-8')


def grade_combo(path, part, selected, test):
    maximum = min(100, max(10, math.ceil(max(m['rate']*100 for m in selected)/10)*10))
    width = max(1000, 100 + len(selected)*112)
    left, right, top, bottom = 84, width-48, 142, 486
    step = (right-left)/len(selected)
    y = lambda rate: bottom - rate*100/maximum*(bottom-top)
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="590" viewBox="0 0 {width} 590">',
           '<rect width="100%" height="100%" fill="white"/>',
           '<g font-family="Microsoft YaHei, Noto Sans CJK SC, sans-serif" fill="#172e42">',
           f'<text x="{width/2}" y="44" text-anchor="middle" font-size="25" font-weight="bold">{escape(part)}：各组3级及以上AE发生率</text>',
           f'<text x="{width/2}" y="78" text-anchor="middle" font-size="16" fill="#536779">分母为该组至少完成1剂接种人数；图内只标百分比</text>']
    if test:
        svg.append(f'<text x="{right}" y="106" text-anchor="end" font-size="15" fill="#98602c">测试数据组合 · 不用于正式医学结论</text>')
    for rate in range(0, maximum+1, 10):
        pos = y(rate/100)
        svg.extend([f'<line x1="{left}" x2="{right}" y1="{pos}" y2="{pos}" stroke="#e2e8ee"/>',
                    f'<text x="{left-12}" y="{pos+5}" text-anchor="end" font-size="15">{rate}%</text>'])
    rows = []
    for i,m in enumerate(selected):
        x = left + step*(i+.5)
        bar_w = min(66, step*0.70)
        pos = y(m['rate'])
        svg.append(f'<rect x="{x-bar_w/2:.1f}" y="{pos:.1f}" width="{bar_w:.1f}" height="{bottom-pos:.1f}" fill="#28789c"/>')
        svg.append(f'<text x="{x:.1f}" y="{pos-10:.1f}" text-anchor="middle" font-size="15">{m["rate"]:.1%}</text>')
        for j,line in enumerate(group_label(m['group']).split(' · ')):
            svg.append(f'<text x="{x:.1f}" y="{bottom+25+j*19}" text-anchor="middle" font-size="15">{escape(line)}</text>')
        rows.append(dict(label=group_label(m['group']),full_label=m['group'],n=m['n'],N=m['N'],
                         rate=m['rate'],evidence=m['id']))
    svg.append('</g></svg>')
    path.write_text('\n'.join(svg), encoding='utf-8')
    path.with_suffix('.json').write_text(json.dumps(dict(chart_type='grade_combo', rows=rows,
        rate_max=maximum, test_only=test), ensure_ascii=False, indent=2), encoding='utf-8')


def sae_group_columns(path, metrics, total, test):
    def color(m):
        group = group_label(m['group']).split(' · ')[0]
        if m['part']=='第二部分':
            return {'第二部分 CTRL':'#83b3d7','第二部分 NS':'#c4c7cb'}.get(group,'#668da9')
        return {'1A组':'#337ab0','2A组':'#337ab0','3A组':'#337ab0',
                '2B组':'#214e75','3B组':'#214e75'}.get(group,'#a8adb3')

    from itertools import groupby

    metrics = sorted(metrics,key=lambda m:(m['part'],m['group']))
    left, top, bottom, step = 75, 117, 488, 115
    width = max(900,left+step*len(metrics)+65)
    right = width-42
    rate_top = max([total['rate'],*(m['rate'] for m in metrics if m['rate'] is not None)])*100
    maximum = min(100,max(10,math.ceil((rate_top+5)/5)*5))
    y = lambda rate: bottom - rate*100/maximum*(bottom-top)
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="610">',
           '<rect width="100%" height="100%" fill="white"/>',
           '<g font-family="Microsoft YaHei, Noto Sans CJK SC, sans-serif" fill="#172e42">',
           f'<text x="{width/2}" y="39" text-anchor="middle" font-size="25" font-weight="bold">各组SAE发生率</text>',
           f'<text x="{width/2}" y="70" text-anchor="middle" font-size="16">SAE去重人数 / 至少完成1剂接种人数</text>']
    if test:
        svg.append(f'<text x="{right}" y="96" text-anchor="end" font-size="15" fill="#98602c">测试数据组合 · 不用于正式医学结论</text>')
    tick_step = max(5,5*math.ceil(maximum/40))
    for rate in range(0,maximum+1,tick_step):
        pos = y(rate/100)
        svg.extend([f'<line x1="{left}" x2="{right}" y1="{pos}" y2="{pos}" stroke="#e2e8ee"/>',
                    f'<text x="{left-12}" y="{pos+5}" text-anchor="end" font-size="15">{rate}%</text>'])
    spacing = (right-left)/len(metrics)
    offset = 0
    for part,items in groupby(metrics,key=lambda m:m['part']):
        count = sum(1 for _ in items)
        start, end = left+spacing*offset, left+spacing*(offset+count)
        if offset:
            svg.append(f'<line x1="{start}" x2="{start}" y1="{top}" y2="{bottom}" stroke="#a7b3bf"/>')
        svg.append(f'<text x="{(start+end)/2}" y="{top-6}" text-anchor="middle" font-size="15" fill="#536779">{escape(part)}</text>')
        offset += count
    rows, labels = [], []
    for i,m in enumerate(metrics):
        x = left+spacing*(i+.5)
        label = group_label(m['group'])
        if m['part']=='第二部分' and not label.startswith('第二部分'):
            label = '第二部分 · '+label
        if m['rate'] is None:
            labels.append(f'<text x="{x}" y="{bottom-9}" text-anchor="middle" font-size="15">N/A</text>')
        else:
            pos = y(m['rate'])
            svg.append(f'<rect x="{x-30}" y="{pos}" width="60" height="{bottom-pos}" fill="{color(m)}"/>')
            labels.extend([f'<text x="{x}" y="{pos-25}" text-anchor="middle" font-size="15" stroke="white" stroke-width="3" paint-order="stroke">{m["rate"]:.2%}</text>',
                           f'<text x="{x}" y="{pos-8}" text-anchor="middle" font-size="14" stroke="white" stroke-width="3" paint-order="stroke">({m["n"]}/{m["N"]})</text>'])
        for j,line in enumerate(label.split(' · ')):
            labels.append(f'<text x="{x}" y="{bottom+25+j*19}" text-anchor="middle" font-size="15">{escape(line)}</text>')
        rows.append(dict(label=label, part=m['part'], full_label=m['group'], n=m['n'], N=m['N'], rate=m['rate'], evidence=m['id']))
    baseline = y(total['rate'])
    svg.extend([f'<line x1="{left}" x2="{right}" y1="{bottom}" y2="{bottom}" stroke="#637687"/>',
                f'<line x1="{left}" x2="{right}" y1="{baseline}" y2="{baseline}" stroke="#c33b32" stroke-width="2" stroke-dasharray="7 5"/>',*labels,
                f'<line x1="{left}" x2="{left+45}" y1="575" y2="575" stroke="#c33b32" stroke-width="2" stroke-dasharray="7 5"/>',
                f'<text x="{left+55}" y="580" font-size="17" fill="#9d3029">总体 {total["rate"]:.2%}（{total["n"]}/{total["N"]}）</text>',
                '</g></svg>'])
    path.write_text('\n'.join(svg),encoding='utf-8')
    path.with_suffix('.json').write_text(json.dumps(dict(chart_type='sae_group_columns',rows=rows,
        overall={k:total[k] for k in ('id','n','N','rate')},test_only=test),ensure_ascii=False,indent=2),encoding='utf-8')


SAE_GROUP_ORDER = {'1A':0,'2A':1,'2B':2,'3A':3,'3B':4,'3C':5,'3D':6,'3E':7,'3月龄':8,'4A':9}
AE_DOSE_COLORS = ('#4472C4','#ED7D31','#70AD47')
AE_CONTROL_DOSE_COLORS = ('#95B3D7','#F4B084','#A9D08E')


def is_control_group(m):
    code = sae_code(sae_short_group(m))
    group = m.get('group', '')
    return code in {'3C', '3D', '3E', '3月龄'} or any(tag in group for tag in ('对照', '安慰剂', 'NS'))


def sae_pooled_group_bars(path, metrics, test):
    metrics = sorted(metrics, key=sae_group_key)
    maximum = sae_maximum(metrics)
    width = max(1000, 90 + len(metrics)*112)
    left, right, top, bottom = 76, width-44, 142, 492
    step = (right-left)/len(metrics)
    y = lambda rate: bottom - rate*100/maximum*(bottom-top)
    def bar_color(m):
        code = sae_code(sae_short_group(m))
        if m.get('part') == '第二部分' and not is_control_group(m):
            return '#668da9'
        if is_control_group(m):
            return '#a8b2bd'
        return '#214e75' if code in {'2B', '3B'} else '#337ab0'
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="600" viewBox="0 0 {width} 600">',
           '<rect width="100%" height="100%" fill="white"/>',
           '<g font-family="Microsoft YaHei, Noto Sans CJK SC, sans-serif" fill="#172e42">',
           f'<text x="{width/2}" y="44" text-anchor="middle" font-size="25" font-weight="bold">各组SAE发生率（合并现场）</text>',
           f'<text x="{width/2}" y="78" text-anchor="middle" font-size="16" fill="#536779">两现场合并计算：SAE去重人数 / 该组至少完成1剂接种人数；图内只标百分比</text>']
    sae_test_mark(svg, right, test)
    legend = [('#337ab0', '试验组（低剂量）'), ('#214e75', '试验组（高剂量）'), ('#a8b2bd', '对照组')]
    if any(m.get('part') == '第二部分' and not is_control_group(m) for m in metrics):
        legend.append(('#668da9', '第二部分'))
    for i, (color, label) in enumerate(legend):
        lx = left + i * 165
        svg.append(f'<rect x="{lx}" y="100" width="22" height="13" fill="{color}"/><text x="{lx+28}" y="112" font-size="15">{label}</text>')
    svg.append(f'<line x1="{left}" x2="{left}" y1="{top}" y2="{bottom}" stroke="#637687"/>')
    svg.append(f'<text x="20" y="{(top+bottom)/2}" transform="rotate(-90 20 {(top+bottom)/2})" text-anchor="middle" font-size="16">SAE发生率（%）</text>')
    for rate in range(0, maximum+1, 10):
        pos = y(rate/100)
        svg.extend([f'<line x1="{left}" x2="{right}" y1="{pos}" y2="{pos}" stroke="#e2e8ee"/>',
                    f'<text x="{left-12}" y="{pos+5}" text-anchor="end" font-size="15">{rate}%</text>'])
    svg.append(f'<line x1="{left}" x2="{right}" y1="{bottom}" y2="{bottom}" stroke="#637687"/>')
    rows = []
    for i, m in enumerate(metrics):
        x = left + step*(i+.5)
        value = m['rate']*100
        bar_w = min(66, step*0.68)
        pos = y(m['rate'])
        if is_control_group(m):
            svg.append(f'<rect x="{left+step*i+4:.1f}" y="{top}" width="{step-8:.1f}" height="{bottom-top}" fill="#f4f6f9"/>')
        svg.append(f'<rect x="{x-bar_w/2:.1f}" y="{pos:.1f}" width="{bar_w:.1f}" height="{bottom-pos:.1f}" fill="{bar_color(m)}"/>')
        svg.append(f'<text x="{x:.1f}" y="{pos-10:.1f}" text-anchor="middle" font-size="15" fill="#172e42">{value:.1f}%</text>')
        lines = sae_xlabel(m).split('\n')
        if is_control_group(m) and '对照' not in ''.join(lines):
            lines.append('（对照）')
        for j, line in enumerate(lines):
            svg.append(f'<text x="{x:.1f}" y="{bottom+25+j*19}" text-anchor="middle" font-size="15">{escape(line)}</text>')
        rows.append(dict(label=sae_xlabel(m).replace('\n',' '), full_label=m['group'], control=is_control_group(m),
                         n=m['n'], N=m['N'], rate=m['rate'], evidence=m['id']))
    svg.append('</g></svg>')
    path.write_text('\n'.join(svg), encoding='utf-8')
    path.with_suffix('.json').write_text(json.dumps(dict(chart_type='sae_pooled_group_bars', axis_max=maximum,
                                                         rows=rows, test_only=test), ensure_ascii=False, indent=2), encoding='utf-8')


def ae_pooled_group_dose_bars(path, metrics, test):
    metrics = [m for m in metrics if m['dose']!='累计' and m['N'] and m['rate'] is not None]
    groups = sorted({sae_short_group(m) for m in metrics},
                    key=lambda label: (label.startswith('第二部分'),
                                       SAE_GROUP_ORDER.get(sae_code(label),99)))
    blocks = []
    for group in groups:
        rows = sorted([m for m in metrics if sae_short_group(m)==group], key=lambda m: int(m['dose']))
        if rows:
            blocks.append((group, rows))
    if not blocks:
        return
    max_doses = max(len(rows) for _, rows in blocks)
    values = [m['rate']*100 for m in metrics]
    maximum = min(100, max(20, math.ceil((max(values, default=0)+1)/10)*10))
    width = max(1120, 150 + len(blocks)*154)
    left, right, top, bottom = 76, width-44, 150, 500
    step = (right-left)/len(blocks)
    y = lambda rate: bottom - rate*100/maximum*(bottom-top)
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="650" viewBox="0 0 {width} 650">',
           '<rect width="100%" height="100%" fill="white"/>',
           '<g font-family="Microsoft YaHei, Noto Sans CJK SC, sans-serif" fill="#172e42">',
           f'<text x="{width/2}" y="44" text-anchor="middle" font-size="25" font-weight="bold">各组别各剂次AE发生率（合并现场）</text>',
           f'<text x="{width/2}" y="78" text-anchor="middle" font-size="16" fill="#536779">两现场合并计算；同组内各剂次无间隙，浅灰底纹为对照组，图内只标百分比</text>']
    sae_test_mark(svg, right, test)
    svg.append(f'<line x1="{left}" x2="{left}" y1="{top}" y2="{bottom}" stroke="#637687"/>')
    svg.append(f'<text x="20" y="{(top+bottom)/2}" transform="rotate(-90 20 {(top+bottom)/2})" text-anchor="middle" font-size="16">AE发生率（%）</text>')
    for rate in range(0, maximum+1, 10):
        pos = y(rate/100)
        svg.extend([f'<line x1="{left}" x2="{right}" y1="{pos}" y2="{pos}" stroke="#e2e8ee"/>',
                    f'<text x="{left-12}" y="{pos+5}" text-anchor="end" font-size="15">{rate}%</text>'])
    svg.append(f'<line x1="{left}" x2="{right}" y1="{bottom}" y2="{bottom}" stroke="#637687"/>')
    rows = []
    for i, (group, items) in enumerate(blocks):
        x = left + step*(i+.5)
        ctrl = is_control_group(items[0])
        if ctrl:
            svg.append(f'<rect x="{left+step*i+4:.1f}" y="{top}" width="{step-8:.1f}" height="{bottom-top}" fill="#f4f6f9"/>')
        inner = step - min(26, step*.16)
        bar_w = min(54, inner/max_doses)
        used = bar_w*len(items)
        start = x - used/2
        palette = AE_CONTROL_DOSE_COLORS if ctrl else AE_DOSE_COLORS
        for j, m in enumerate(items):
            value = m['rate']*100
            bx = start + j*bar_w
            pos = y(m['rate'])
            color = palette[(int(m['dose'])-1)%len(palette)]
            svg.append(f'<rect x="{bx:.1f}" y="{pos:.1f}" width="{bar_w:.1f}" height="{bottom-pos:.1f}" fill="{color}"/>')
            svg.append(f'<text x="{bx+bar_w/2:.1f}" y="{pos-10:.1f}" text-anchor="middle" font-size="14">{value:.1f}%</text>')
            svg.append(f'<text x="{bx+bar_w/2:.1f}" y="{bottom+22}" text-anchor="middle" font-size="13">第{m["dose"]}剂</text>')
            rows.append(dict(label=group, dose=m['dose'], full_label=m['group'], control=ctrl,
                             n=m['n'], N=m['N'], rate=m['rate'], evidence=m['id']))
        lines = sae_xlabel(items[0]).split('\n')
        if ctrl and '对照' not in ''.join(lines):
            lines.append('（对照）')
        for j, line in enumerate(lines):
            svg.append(f'<text x="{x:.1f}" y="{bottom+48+j*19}" text-anchor="middle" font-size="16">{escape(line)}</text>')
    for dose, color in zip(range(1, max_doses+1), AE_DOSE_COLORS):
        lx = left + (dose-1)*92
        svg.append(f'<rect x="{lx}" y="100" width="22" height="13" fill="{color}"/><text x="{lx+28}" y="112" font-size="15">第{dose}剂</text>')
    ctrl_x = left + max_doses*92 + 24
    svg.append(f'<rect x="{ctrl_x}" y="100" width="22" height="13" fill="#f4f6f9" stroke="#cbd4df"/><text x="{ctrl_x+28}" y="112" font-size="15">对照组（浅色）</text>')
    svg.append('</g></svg>')
    path.write_text('\n'.join(svg), encoding='utf-8')
    path.with_suffix('.json').write_text(json.dumps(dict(chart_type='ae_pooled_group_dose_bars', axis_max=maximum,
                                                         rows=rows, test_only=test), ensure_ascii=False, indent=2), encoding='utf-8')


def sae_short_group(m):
    label = group_label(m['group']).split(' · ')[0]
    if '第二部分' in m['group']:
        return '第二部分' + label.replace('第二部分', '').strip()
    return label


def sae_code(label):
    return label[:-1] if label.endswith('组') and label[:-1] in SAE_GROUP_ORDER else label


def sae_group_key(m):
    label = sae_short_group(m)
    if label.startswith('第二部分'):
        return (2, 0)
    return (0, SAE_GROUP_ORDER.get(sae_code(label), 99))


def sae_xlabel(m):
    label = group_label(m['group'])
    if '第二部分' in m['group']:
        base = label.replace('第二部分', '').replace('·', '').strip()
        return '第二部分\n' + base
    return label.split(' · ')[0]


def sae_maximum(metrics):
    values = [m['rate']*100 for m in metrics if m['rate'] is not None]
    return min(100, max(10, math.ceil(max(values, default=0)/10)*10))


def sae_test_mark(svg, right, test):
    if test:
        svg.append(f'<text x="{right}" y="106" text-anchor="end" font-size="15" fill="#98602c">测试数据组合 · 不用于正式医学结论</text>')


def sae_site_group_bars(path, site, metrics, test):
    metrics = sorted(metrics, key=sae_group_key)
    maximum = sae_maximum(metrics)
    width = max(1000, 90 + len(metrics)*112)
    left, right, top, bottom = 76, width-44, 128, 486
    step = (right-left)/len(metrics)
    y = lambda rate: bottom - rate*100/maximum*(bottom-top)
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="590" viewBox="0 0 {width} 590">',
           '<rect width="100%" height="100%" fill="white"/>',
           '<g font-family="Microsoft YaHei, Noto Sans CJK SC, sans-serif" fill="#172e42">',
           f'<text x="{width/2}" y="44" text-anchor="middle" font-size="25" font-weight="bold">{escape(site)}各组SAE发生率</text>',
           f'<text x="{width/2}" y="78" text-anchor="middle" font-size="16" fill="#536779">SAE去重人数 / 该组实际接种人数；图内只标百分比</text>']
    sae_test_mark(svg, right, test)
    svg.append(f'<line x1="{left}" x2="{left}" y1="{top}" y2="{bottom}" stroke="#637687"/>')
    svg.append(f'<text x="20" y="{(top+bottom)/2}" transform="rotate(-90 20 {(top+bottom)/2})" text-anchor="middle" font-size="16">SAE发生率（%）</text>')
    for rate in range(0, maximum+1, 10):
        pos = y(rate/100)
        svg.extend([f'<line x1="{left}" x2="{right}" y1="{pos}" y2="{pos}" stroke="#e2e8ee"/>',
                    f'<text x="{left-12}" y="{pos+5}" text-anchor="end" font-size="15">{rate}%</text>'])
    svg.append(f'<line x1="{left}" x2="{right}" y1="{bottom}" y2="{bottom}" stroke="#637687"/>')
    rows = []
    for i,m in enumerate(metrics):
        x = left + step*(i+.5)
        value = m['rate']*100
        bar_w = min(66, step*0.70)
        pos = y(m['rate'])
        svg.append(f'<rect x="{x-bar_w/2:.1f}" y="{pos:.1f}" width="{bar_w:.1f}" height="{bottom-pos:.1f}" fill="#4472C4"/>')
        svg.append(f'<text x="{x:.1f}" y="{pos-10:.1f}" text-anchor="middle" font-size="15" fill="#172e42">{value:.1f}%</text>')
        for j,line in enumerate(sae_xlabel(m).split('\n')):
            svg.append(f'<text x="{x:.1f}" y="{bottom+25+j*19}" text-anchor="middle" font-size="15">{escape(line)}</text>')
        rows.append(dict(site=site,label=sae_xlabel(m).replace('\n',' '),full_label=m['group'],n=m['n'],N=m['N'],rate=m['rate'],evidence=m['id']))
    svg.append('</g></svg>')
    path.write_text('\n'.join(svg), encoding='utf-8')
    path.with_suffix('.json').write_text(json.dumps(dict(chart_type='sae_site_group_bars',site=site,axis_max=maximum,rows=rows,test_only=test),ensure_ascii=False,indent=2),encoding='utf-8')


def sae_site_group_compare(path, metrics, sites, test):
    s1, s2 = sites[0], sites[1]
    lookup = {(m['site'], sae_short_group(m)):m for m in metrics}
    common = sorted(set(sae_short_group(m) for m in metrics if m['site']==s1) &
                    set(sae_short_group(m) for m in metrics if m['site']==s2),
                    key=lambda label: (label.startswith('第二部分'), SAE_GROUP_ORDER.get(sae_code(label),99)))
    selected = [m for label in common for m in (lookup[(s1,label)], lookup[(s2,label)])]
    maximum = sae_maximum(selected)
    width = max(900, 100 + len(common)*180)
    left, right, top, bottom = 84, width-48, 142, 490
    step = (right-left)/len(common)
    y = lambda rate: bottom - rate*100/maximum*(bottom-top)
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="590" viewBox="0 0 {width} 590">',
           '<rect width="100%" height="100%" fill="white"/>',
           '<g font-family="Microsoft YaHei, Noto Sans CJK SC, sans-serif" fill="#172e42">',
           f'<text x="{width/2}" y="44" text-anchor="middle" font-size="25" font-weight="bold">两现场同组别SAE发生率对比</text>',
           f'<text x="{width/2}" y="78" text-anchor="middle" font-size="16" fill="#536779">仅比较两现场均有接种的同一组别；图内只标百分比</text>']
    sae_test_mark(svg, right, test)
    svg.append(f'<line x1="{left}" x2="{left}" y1="{top}" y2="{bottom}" stroke="#637687"/>')
    svg.append(f'<text x="20" y="{(top+bottom)/2}" transform="rotate(-90 20 {(top+bottom)/2})" text-anchor="middle" font-size="16">SAE发生率（%）</text>')
    for rate in range(0, maximum+1, 10):
        pos = y(rate/100)
        svg.extend([f'<line x1="{left}" x2="{right}" y1="{pos}" y2="{pos}" stroke="#e2e8ee"/>',
                    f'<text x="{left-12}" y="{pos+5}" text-anchor="end" font-size="15">{rate}%</text>'])
    svg.append(f'<line x1="{left}" x2="{right}" y1="{bottom}" y2="{bottom}" stroke="#637687"/>')
    rows = []
    for i,label in enumerate(common):
        x = left + step*(i+.5)
        for site,color,side in [(s1,'#4472C4',-1),(s2,'#ED7D31',1)]:
            m = lookup[(site,label)]
            value = m['rate']*100
            bar_w = min(64, step*0.36)
            bx = x + side*bar_w/2
            pos = y(m['rate'])
            svg.append(f'<rect x="{bx-bar_w/2:.1f}" y="{pos:.1f}" width="{bar_w:.1f}" height="{bottom-pos:.1f}" fill="{color}"/>')
            svg.append(f'<text x="{bx:.1f}" y="{pos-10:.1f}" text-anchor="middle" font-size="14">{value:.1f}%</text>')
            rows.append(dict(site=site,label=label,full_label=m['group'],n=m['n'],N=m['N'],rate=m['rate'],evidence=m['id']))
        svg.append(f'<text x="{x:.1f}" y="{bottom+28}" text-anchor="middle" font-size="17">{escape(label)}</text>')
    svg.append(f'<rect x="{left}" y="91" width="24" height="13" fill="#4472C4"/><text x="{left+32}" y="103" font-size="16">{escape(s1)}</text>')
    svg.append(f'<rect x="{left+130}" y="91" width="24" height="13" fill="#ED7D31"/><text x="{left+162}" y="103" font-size="16">{escape(s2)}</text>')
    svg.append('</g></svg>')
    path.write_text('\n'.join(svg), encoding='utf-8')
    path.with_suffix('.json').write_text(json.dumps(dict(chart_type='sae_site_group_compare',sites=sites,groups=common,axis_max=maximum,rows=rows,test_only=test),ensure_ascii=False,indent=2),encoding='utf-8')


def ae_site_group_dose_bars(path, site, metrics, test):
    metrics = [m for m in metrics if m['dose']!='累计' and m['N'] and m['rate'] is not None]
    groups = sorted({sae_short_group(m) for m in metrics},
                    key=lambda label: (label.startswith('第二部分'),
                                       SAE_GROUP_ORDER.get(sae_code(label),99)))
    blocks=[]
    for group in groups:
        rows=sorted([m for m in metrics if sae_short_group(m)==group],
                    key=lambda m:int(m['dose']))
        if rows: blocks.append((group, rows))
    max_doses=max(len(rows) for _,rows in blocks)
    values=[m['rate']*100 for m in metrics]
    maximum=min(100,max(20,math.ceil((max(values,default=0)+1)/10)*10))
    width=max(1100, 150+len(blocks)*154)
    left,right,top,bottom=76,width-44,150,500
    step=(right-left)/len(blocks)
    y=lambda rate: bottom-rate*100/maximum*(bottom-top)
    svg=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="640" viewBox="0 0 {width} 640">',
         '<rect width="100%" height="100%" fill="white"/>',
         '<g font-family="Microsoft YaHei, Noto Sans CJK SC, sans-serif" fill="#172e42">',
         f'<text x="{width/2}" y="44" text-anchor="middle" font-size="25" font-weight="bold">{escape(site)}各组别各剂次AE发生率</text>',
         f'<text x="{width/2}" y="78" text-anchor="middle" font-size="16" fill="#536779">单一发生率柱；同组内各剂次无间隙，图内只标百分比</text>']
    sae_test_mark(svg,right,test)
    svg.append(f'<line x1="{left}" x2="{left}" y1="{top}" y2="{bottom}" stroke="#637687"/>')
    svg.append(f'<text x="20" y="{(top+bottom)/2}" transform="rotate(-90 20 {(top+bottom)/2})" text-anchor="middle" font-size="16">AE发生率（%）</text>')
    for rate in range(0,maximum+1,10):
        pos=y(rate/100)
        svg.extend([f'<line x1="{left}" x2="{right}" y1="{pos}" y2="{pos}" stroke="#e2e8ee"/>',
                    f'<text x="{left-12}" y="{pos+5}" text-anchor="end" font-size="15">{rate}%</text>'])
    svg.append(f'<line x1="{left}" x2="{right}" y1="{bottom}" y2="{bottom}" stroke="#637687"/>')
    rows=[]
    for i,(group,items) in enumerate(blocks):
        x=left+step*(i+.5)
        inner=step-min(26,step*.16)
        bar_w=min(54,inner/max_doses)
        used=bar_w*len(items)
        start=x-used/2
        for j,m in enumerate(items):
            value=m['rate']*100
            bx=start+j*bar_w
            pos=y(m['rate'])
            color=AE_DOSE_COLORS[(int(m['dose'])-1)%len(AE_DOSE_COLORS)]
            svg.append(f'<rect x="{bx:.1f}" y="{pos:.1f}" width="{bar_w:.1f}" height="{bottom-pos:.1f}" fill="{color}"/>')
            svg.append(f'<text x="{bx+bar_w/2:.1f}" y="{pos-10:.1f}" text-anchor="middle" font-size="14">{value:.1f}%</text>')
            svg.append(f'<text x="{bx+bar_w/2:.1f}" y="{bottom+22}" text-anchor="middle" font-size="13">第{m["dose"]}剂</text>')
            rows.append(dict(site=site,label=group,dose=m['dose'],full_label=m['group'],n=m['n'],N=m['N'],rate=m['rate'],evidence=m['id']))
        for j,line in enumerate(sae_xlabel(items[0]).split('\n')):
            svg.append(f'<text x="{x:.1f}" y="{bottom+48+j*19}" text-anchor="middle" font-size="16">{escape(line)}</text>')
    for dose,color in zip(range(1,max_doses+1),AE_DOSE_COLORS):
        lx=left+(dose-1)*92
        svg.append(f'<rect x="{lx}" y="100" width="22" height="13" fill="{color}"/><text x="{lx+28}" y="112" font-size="15">第{dose}剂</text>')
    svg.append('</g></svg>')
    path.write_text('\n'.join(svg),encoding='utf-8')
    path.with_suffix('.json').write_text(json.dumps(dict(chart_type='ae_site_group_dose_bars',site=site,axis_max=maximum,rows=rows,test_only=test),ensure_ascii=False,indent=2),encoding='utf-8')


def ae_site_group_dose_compare(path, metrics, sites, test):
    s1,s2=sites[0],sites[1]
    lookup={(m['site'],sae_short_group(m),m['dose']):m for m in metrics}
    groups=sorted({sae_short_group(m) for m in metrics},
                  key=lambda label: (label.startswith('第二部分'),
                                     SAE_GROUP_ORDER.get(sae_code(label),99)))
    blocks=[]
    for group in groups:
        pairs=[]
        for dose in sorted({m['dose'] for m in metrics if sae_short_group(m)==group},key=int):
            if (s1,group,dose) in lookup and (s2,group,dose) in lookup:
                pairs.append((dose,lookup[(s1,group,dose)],lookup[(s2,group,dose)]))
        if pairs: blocks.append((group,pairs))
    selected=[m for _,pairs in blocks for pair in pairs for m in pair[1:]]
    values=[m['rate']*100 for m in selected]
    maximum=min(100,max(20,math.ceil((max(values,default=0)+1)/10)*10))
    width=max(1000,140+len(blocks)*200)
    left,right,top,bottom=84,width-48,150,500
    step=(right-left)/len(blocks)
    y=lambda rate: bottom-rate*100/maximum*(bottom-top)
    svg=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="640" viewBox="0 0 {width} 640">',
         '<rect width="100%" height="100%" fill="white"/>',
         '<g font-family="Microsoft YaHei, Noto Sans CJK SC, sans-serif" fill="#172e42">',
         f'<text x="{width/2}" y="44" text-anchor="middle" font-size="25" font-weight="bold">两现场同组别同剂次AE发生率对比</text>',
         f'<text x="{width/2}" y="78" text-anchor="middle" font-size="16" fill="#536779">仅纳入两现场均有接种的同组别同剂次；图内只标百分比</text>']
    sae_test_mark(svg,right,test)
    svg.append(f'<line x1="{left}" x2="{left}" y1="{top}" y2="{bottom}" stroke="#637687"/>')
    svg.append(f'<text x="20" y="{(top+bottom)/2}" transform="rotate(-90 20 {(top+bottom)/2})" text-anchor="middle" font-size="16">AE发生率（%）</text>')
    for rate in range(0,maximum+1,10):
        pos=y(rate/100)
        svg.extend([f'<line x1="{left}" x2="{right}" y1="{pos}" y2="{pos}" stroke="#e2e8ee"/>',
                    f'<text x="{left-12}" y="{pos+5}" text-anchor="end" font-size="15">{rate}%</text>'])
    svg.append(f'<line x1="{left}" x2="{right}" y1="{bottom}" y2="{bottom}" stroke="#637687"/>')
    rows=[]
    for i,(group,pairs) in enumerate(blocks):
        x=left+step*(i+.5)
        pair_gap=6
        pair_w=min(58,(step-26-(len(pairs)-1)*pair_gap)/len(pairs))
        bar_w=pair_w/2
        used=pair_w*len(pairs)+pair_gap*(len(pairs)-1)
        start=x-used/2
        for j,(dose,a,b) in enumerate(pairs):
            pc=start+j*(pair_w+pair_gap)+pair_w/2
            for m,color,side in [(a,'#2f5597',-1),(b,'#ED7D31',1)]:
                value=m['rate']*100
                bx=pc+side*bar_w/2
                pos=y(m['rate'])
                svg.append(f'<rect x="{bx-bar_w/2:.1f}" y="{pos:.1f}" width="{bar_w:.1f}" height="{bottom-pos:.1f}" fill="{color}"/>')
                svg.append(f'<text x="{bx:.1f}" y="{pos-9:.1f}" text-anchor="middle" font-size="13">{value:.1f}%</text>')
                rows.append(dict(site=m['site'],label=group,dose=dose,full_label=m['group'],n=m['n'],N=m['N'],rate=m['rate'],evidence=m['id']))
            svg.append(f'<text x="{pc:.1f}" y="{bottom+46}" text-anchor="middle" font-size="13">第{dose}剂</text>')
        for j,line in enumerate(sae_xlabel(pairs[0][1]).split('\n')):
            svg.append(f'<text x="{x:.1f}" y="{bottom+24+j*19}" text-anchor="middle" font-size="16">{escape(line)}</text>')
    svg.append(f'<rect x="{left}" y="100" width="22" height="13" fill="#2f5597"/><text x="{left+28}" y="112" font-size="15">{escape(s1)}</text>')
    svg.append(f'<rect x="{left+128}" y="100" width="22" height="13" fill="#ED7D31"/><text x="{left+156}" y="112" font-size="15">{escape(s2)}</text>')
    svg.append('</g></svg>')
    path.write_text('\n'.join(svg),encoding='utf-8')
    path.with_suffix('.json').write_text(json.dumps(dict(chart_type='ae_site_group_dose_compare',sites=sites,axis_max=maximum,rows=rows,test_only=test),ensure_ascii=False,indent=2),encoding='utf-8')


def export_charts(result, source, joined, out, test=False):
    folder = out/'charts'
    folder.mkdir()
    index = []
    ae_groups = [m for m in result['metrics'] if m['scope']=='组别' and m['kind']=='AE'
                 and m['category']=='总体' and m['dose']!='累计'
                 and m['status']=='verified' and m['rate'] is not None and m['N']]
    if ae_groups:
        ae_pooled_group_dose_bars(folder/'ae-group-dose.svg', ae_groups, test)
        index.append('ae-group-dose.svg')
    sae_groups = [m for m in joined['metrics'] if m['scope']=='组别'
                  and m['status']=='verified' and m['rate'] is not None]
    if sae_groups:
        sae_pooled_group_bars(folder/'sae-group.svg', sae_groups, test)
        index.append('sae-group.svg')
    if source['soc_composition']:
        rows = [dict(label=r['name'],value=r['fraction']*100,
                     display=f"{r['pt_rows']}条 · {r['fraction']:.2%}",evidence=r['code'])
                for r in source['soc_composition']]
        soc_pie(folder/'sae-soc.svg', rows, source['counts']['raw_pt_rows'], test)
        index.append('sae-soc.svg')
    events,symptoms=grade_symptoms(result)
    if symptoms:
        from analyze import subject
        people = len({subject(e) for e in events})
        single = [r for r in symptoms if r['value']==1]
        displayed = [r for r in symptoms if r['value']>1]
        if single:
            sources = {src for r in single for src in r['evidence']}
            people_other = len({subject(e) for e in events if e['_source'] in sources})
            displayed.append(dict(label=f'其他（{len({r["label"] for r in single})}个术语）',
                                  category='其他', color=GRADE_COLORS['其他'], value=len(single),
                                  display=f'{len(single)}例次 / {people_other}人', people=people_other,
                                  evidence=sorted(sources), terms=single))
        bars(folder/'grade3-symptoms.svg',f'3级及以上不良事件的事件构成（{len(events)}例次 / {people}人）',
             '仅1例次的术语合并为其他；右侧分别列出例次和去重人数',displayed,False,test)
        index.append('grade3-symptoms.svg')
    grade = [m for m in result['metrics'] if m['scope']=='组别' and m['dose']=='累计'
             and m['kind']=='≥3级AE' and m['category']=='总体']
    for num,part in enumerate(sorted({m['part'] for m in grade}),1):
        selected = [m for m in grade if m['part']==part]
        if len(selected)>1 and all(m['status']=='verified' and m['rate'] is not None for m in selected):
            name=f'grade3-{num}-combo.svg'
            grade_combo(folder/name,part,selected,test)
            index.append(name)
    ae_site = [m for m in result['metrics'] if m['scope']=='现场组别' and m['kind']=='AE'
               and m['category']=='总体' and m['dose']!='累计'
               and m['status']=='verified' and m['rate'] is not None and m['N']]
    ae_sites=sorted({m['site'] for m in ae_site})
    if len(ae_sites)==2:
        common_ae = set(sae_short_group(m) for m in ae_site if m['site']==ae_sites[0]) & \
                    set(sae_short_group(m) for m in ae_site if m['site']==ae_sites[1])
        if common_ae:
            name='ae-site-compare.svg'
            ae_site_group_dose_compare(folder/name,ae_site,ae_sites,test)
            index.append(name)
    site_groups = [m for m in joined['metrics'] if m['scope']=='现场组别'
                   and m['status']=='verified' and m['rate'] is not None]
    sae_sites = sorted({m['site'] for m in site_groups})
    if len(sae_sites)==2:
        common_sae = set(sae_short_group(m) for m in site_groups if m['site']==sae_sites[0]) & \
                     set(sae_short_group(m) for m in site_groups if m['site']==sae_sites[1])
        if common_sae:
            name = 'sae-site-compare.svg'
            sae_site_group_compare(folder/name, site_groups, sae_sites, test)
            index.append(name)
    (folder/'index.json').write_text(json.dumps(index,ensure_ascii=False,indent=2),encoding='utf-8')
    return index
