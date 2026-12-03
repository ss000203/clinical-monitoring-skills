"""Export report tables and figure blocks as Feishu XML with explicit merged headers."""
from html import escape
from pathlib import Path
import json

# 人工栏目占位：飞书 XML 只接受基础色相/light-{色相}，yellow 为合法值
MANUAL_HIGHLIGHT = "yellow"
MANUAL_TEMPLATE = "【待人工填写：{label}】"


def cell(value='/', header=False, **attrs):
    attributes = {'vertical-align':'middle', **attrs}
    if header: attributes['background-color']='rgb(217,245,214)'
    attributes=''.join(f' {k}="{v}"' for k,v in attributes.items())
    raw = '/' if (value is None or str(value) == '') else str(value)
    text=escape(raw)
    return f'<td{attributes}><p align="center">'+(f'<b>{text}</b>' if header else text)+'</p></td>'


def manual_placeholder(label):
    """人工填写栏目的统一占位：黄色底纹 + 方括号标签，填完需清除底纹。"""
    return f'<span background-color="{MANUAL_HIGHLIGHT}">{escape(MANUAL_TEMPLATE.format(label=label))}</span>'


def figure_name(fig):
    return f'图{fig["figure_no"]} {fig["name"]}'


def figure_image(fig, display_px=810):
    """Write native pixel size + display scale, matching existing report images.

    `path` uploads the local chart file when the XML is written; the attribute is
    never omitted so the server cannot degrade the image block into an empty paragraph.
    """
    native_w, native_h = fig.get("width"), fig.get("height")
    if native_w and native_h:
        scale = round(display_px / native_w, 3)
        return (f'<img path="@./{fig["file"]}" width="{native_w}" height="{native_h}"'
                f' scale="{scale:.3f}"/>')
    return f'<img path="@./{fig["file"]}" width="{display_px}"/>'


def figure_block(fig, width=810):
    """图名段 → 图片段 → 解读段（整行展示）。"""
    name = escape(figure_name(fig))
    interp = escape(fig.get("interpretation") or "")
    return (f'<p align="center"><b>{name}</b></p>'
            f'<p align="center">{figure_image(fig, width)}</p>'
            f'<p>{interp}</p>')


def figure_pair(a, b, width=520):
    """同一 grid 左右两栏；栏内为“图名 + 换行 + 图片”，图名与图不拆段。"""
    def column(fig):
        name = escape(figure_name(fig))
        return (f'<column width-ratio="0.5"><p align="center"><b>{name}</b><br/>'
                f'{figure_image(fig, width)}</p></column>')
    interp = escape((a.get("interpretation") or "") + " " + (b.get("interpretation") or ""))
    return f'<grid>{column(a)}{column(b)}</grid><p>{interp}</p>'


def figure_section(manifest, width_full=810, width_pair=520):
    """按 manifest 顺序输出图段；成对的图放入同一 grid（每行两张）。"""
    figures = [m for m in manifest if m.get("status") == "created"]
    figures.sort(key=lambda m: m.get("figure_no") or 10 ** 6)
    parts, pending = [], []

    def flush_pending():
        while pending:
            group = pending.pop(0)
            items = group["items"]
            for i in range(0, len(items), 2):
                chunk = items[i:i + 2]
                if len(chunk) == 2:
                    parts.append(figure_pair(chunk[0], chunk[1], width_pair))
                else:
                    parts.append(figure_block(chunk[0], width_pair))

    for fig in figures:
        if fig.get("pair"):
            if pending and pending[0]["key"] != fig["pair"]:
                flush_pending()
            if not pending:
                pending.append({"key": fig["pair"], "items": []})
            pending[0]["items"].append(fig)
        else:
            flush_pending()
            parts.append(figure_block(fig, width_full))
    flush_pending()
    return "".join(parts)


def export_figures(out, manifest):
    out = Path(out)
    (out / 'figures.xml').write_text(figure_section(manifest), encoding='utf-8')




def rate(value):
    return '/' if value is None else f'{value:.2f}%'


def count_pair(n, events):
    return '/' if n is None or events is None else f'{n}人／{events}次'


def progress_table(facts, links=None, attachments=None):
    doses=facts['doses']
    parts=['<table><tbody><tr>']
    for title in ('试验现场','样本量','筛选'):
        parts.append(cell(title,True,rowspan=2))
    parts.append(cell('入组',True,colspan=2))
    if doses:parts.append(cell('接种',True,colspan=len(doses)))
    for title in ('脱落','30分钟AE','3级AE','SAE','偏离','违背'):
        parts.append(cell(title,True,rowspan=2))
    parts.append('</tr><tr>'+cell('入组人数',True)+cell('入组比例',True))
    parts.extend(cell(f'第{d}剂',True) for d in doses)
    parts.append('</tr>')
    for site,row in [*facts['sites'].items(),('合计',facts['totals'])]:
        ae30=row.get('ae30')
        if isinstance(ae30,dict):ae30=sum(ae30.values())
        values=[site,row.get('planned'),row.get('screened'),row.get('enrolled'),rate(row.get('enrollment_pct'))]
        values.extend((row.get('vaccinations') or {}).get(d) for d in doses)
        values.extend([row.get('dropouts'),None if ae30 is None else str(ae30)+'次',count_pair(row.get('grade3_people'),row.get('grade3')),count_pair(row.get('sae_people'),row.get('sae_events')),row.get('deviations'),row.get('violations')])
        parts.append('<tr>'+''.join(cell(v) for v in values)+'</tr>')
    # 末行列名固定为“数据链接”：样本量填“/”；“入组人数+入组比例”合并为 colspan="2" 放“入组”链接；其余指标各占 1 列且无链接时填“/”
    links=links or {}
    attachments=attachments or {}
    roles=['plans','screen','enroll']+['vaccination:'+d for d in doses]+['dropout_included','ae30_included','grade3_included','sae','deviation','violation']
    labels={'screen':'筛选','enroll':'入组','dropout_included':'脱落','ae30_included':'30分钟AE',
            'grade3_included':'3级AE','sae':'SAE','deviation':'偏离','violation':'违背'}
    for d in doses: labels['vaccination:'+d]=f'第{d}剂'
    parts.append('<tr>'+cell('数据链接'))
    for role in roles:
        span_attr = ' colspan="2"' if role == 'enroll' else ''
        if role=='plans':
            parts.append(cell('/'))
        elif attachments.get(role):
            path,name=attachments[role]
            if not name.lower().endswith(('.xlsx','.xls')):
                raise ValueError('数据链接附件名必须保留Excel扩展名，否则会被识别为application/octet-stream而无法打开；建议改用云空间文件链接')
            parts.append(f'<td{span_attr} vertical-align="middle"><p align="center"><source path="'+escape(path,quote=True)+'" name="'+escape(name,quote=True)+'"/></p></td>')
        elif links.get(role):
            url=links[role]
            if not url.startswith('https://'):raise ValueError('明细链接须为已核验HTTPS链接')
            parts.append(f'<td{span_attr} vertical-align="middle"><p align="center"><a href="'+escape(url,quote=True)+'">'+labels[role]+'</a></p></td>')
        else:
            parts.append(cell('/', colspan=2) if role == 'enroll' else cell('/'))
    parts.append('</tr></tbody></table>')
    return ''.join(parts)


def ae_tables(facts):
    rows=facts.get('ae_grade_table')
    if rows is None:return ''
    parts=[]
    for site in sorted({r['site'] for r in rows}):
        # 一个现场一张整合表；某等级在本现场例数与例次均为 0 时省略该等级列组
        site_rows=[r for r in rows if r['site']==site]
        grades=['全部AE']
        for level in [f'{i}级AE' for i in range(1,6)]:
            key=level.removesuffix('AE')
            if any((r.get('n') or 0)>0 or (r.get('events') or 0)>0 for r in site_rows if r['grade']==key):
                grades.append(level)
        parts.append('<h3>'+escape(site+'：不良事件发生情况')+'</h3><table><colgroup><col width="140"/><col width="80"/><col width="100"/>'+('<col width="80"/>'*(3*len(grades)))+'</colgroup><tbody><tr>')
        for title in ('组别','剂次','接种人数N'):
            parts.append(cell(title,True,rowspan=2))
        parts.extend(cell(g,True,colspan=3) for g in grades)
        parts.append('</tr><tr>'+''.join(cell(t,True) for _ in grades for t in ('例数','例次','发生率'))+'</tr>')
        groups=sorted({(r['group'],r['age']) for r in site_rows})
        for group,age in groups:
            doses=sorted({r['dose'] for r in site_rows if r['group']==group},key=int)
            for i,d in enumerate(doses):
                rr={r['grade']:r for r in site_rows if (r['group'],r['dose'])==(group,d)}
                parts.append('<tr>')
                if i==0:parts.append(cell(group if age in group else group+' '+age,rowspan=len(doses)))
                parts.extend([cell('第'+d+'剂'),cell(rr[grades[0]]['N'])])
                for grade in grades:
                    r=rr[grade if grade=='全部AE' else grade.removesuffix('AE')]
                    parts.extend([cell(r['n']),cell(r['events']),cell(rate(r['pct']))])
                parts.append('</tr>')
        parts.append('</tbody></table>')
    return ''.join(parts)


def export_document_parts(out,facts):
    out=Path(out)
    (out/'progress_table.xml').write_text(progress_table(facts),encoding='utf-8')
    (out/'ae_tables.xml').write_text(ae_tables(facts),encoding='utf-8')


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('--facts',required=True)
    parser.add_argument('--out',required=True)
    args=parser.parse_args()
    export_document_parts(args.out,json.loads(Path(args.facts).read_text(encoding='utf-8')))
