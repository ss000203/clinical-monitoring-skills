"""SAE diagnosis composition by event count; no inferred SOC coding."""
from collections import Counter
import json
import math
from xml.sax.saxutils import escape


def export_sae_pie(result, out):
    folder = out/'charts'
    folder.mkdir(exist_ok=True)
    if any(i['code'] in {'sae_latest','sae_cancel','identity'} for i in result['issues']):
        return []
    names = [r['SAE的医学术语（诊断）'].strip() for r in result['sae_events']]
    if not names or any(not n for n in names):
        return []
    counts = sorted(Counter(names).items(),key=lambda pair:(-pair[1],pair[0]))
    total = len(names)
    rows = [{'name':n,'events':v,'total':total,'proportion':v/total} for n,v in counts]
    (folder/'sae-diagnosis.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
    height = max(700,120+len(rows)*54)
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="1900" height="{height}">',
           '<rect width="100%" height="100%" fill="white"/>',
           '<g font-family="Microsoft YaHei,Noto Sans CJK SC,sans-serif" fill="#243746">',
           f'<text x="35" y="45" font-size="26">SAE名称构成（共{total}例次）</text>']
    angle = -math.pi/2
    for i,row in enumerate(rows):
        proportion = row['proportion']; end = angle+2*math.pi*proportion
        color = f'hsl({(i*137.508)%360:.2f},55%,48%)'
        if proportion==1:
            svg.append(f'<circle cx="325" cy="355" r="240" fill="{color}"/>')
        else:
            x1,y1=325+240*math.cos(angle),355+240*math.sin(angle)
            x2,y2=325+240*math.cos(end),355+240*math.sin(end)
            svg.append(f'<path d="M325 355 L{x1} {y1} A240 240 0 {int(proportion>.5)} 1 {x2} {y2} Z" fill="{color}" stroke="white" stroke-width="2"/>')
        y=100+i*54
        svg += [f'<rect x="620" y="{y-18}" width="20" height="20" fill="{color}"/>',
                f'<text x="655" y="{y}" font-size="17">{i+1}. {escape(row["name"])}</text>',
                f'<text x="655" y="{y+21}" font-size="16">{row["events"]}例次 / {total}例次（{proportion:.1%}）</text>']
        angle=end
    svg+=['</g></svg>']
    (folder/'sae-diagnosis.svg').write_text('\n'.join(svg),encoding='utf-8')
    return [{'file':'sae-diagnosis.svg','unit':'例次','denominator':total,'classification':'最新SAE诊断名称；非SOC'}]
