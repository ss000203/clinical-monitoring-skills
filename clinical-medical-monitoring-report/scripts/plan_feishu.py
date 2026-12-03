"""Prepare local XML edits for a Feishu document copied from the report template."""

import argparse
from html import escape
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET


import os
SOURCE_ID = os.getenv('MONITOR_TEMPLATE_ID')
OLD_GRADE_LINK = os.getenv('MONITOR_OLD_GRADE_LINK')
DOC_BASE = os.getenv('MONITOR_DOC_BASE', '').rstrip('/')
METADATA = ('项目名称', '临床试验编号/版本号', '报告周期', '医学监查员', '报告日期', '上次数据周期')
SLOTS = {
    '1. 接种进度': '1.接种进度',
    '3.1 总体情况': '3.1总体情况',
    '3.2.1 AE组别对比': '3.2.1AE组别对比',
    '3.2.2 SAE组别对比': '3.2.2SAE组别对比',
    '3.3 SAE与AESI情况': '3.3SAE与AESI情况',
    '3.4 3级及以上不良事件情况': '3.43级及以上不良事件情况',
    '3.5.1 第一部分（2月龄）': '3.5.1第一部分（2月龄，试验制剂）',
    '3.5.2 第二部分（2月龄）': '3.5.2第二部分（2月龄，CTRL）',
    '3.6.1 AE现场对比': '3.6.1AE现场对比',
    '3.6.2 SAE现场对比': '3.6.2SAE现场对比',
    '4. IDMC建议': '4.IDMC建议',
    '1. 潜在安全性信号识别': '1.潜在安全性信号识别',
    '1.1 本次新发现潜在信号情况': '1.1本次新发现潜在信号情况',
    '1.2 既往识别的潜在安全性信号情况': '1.2既往识别的潜在安全性信号情况',
    '2.1 本次监查发现问题': '2.1本次监查发现问题',
    '2.1.1 不良事件': '2.1.1不良事件',
    '2.1.2 合并疫苗': '2.1.2合并疫苗',
    '2.1.3 合并用药': '2.1.3合并用药',
    '2.2 既往遗留问题': '2.2既往遗留问题',
    '五、总结': '五.总结',
}


def normalized(node):
    return re.sub(r'\s+', '', ''.join(node.itertext()))


def sections(markdown):
    parts = {}
    current = None
    for line in markdown.splitlines():
        heading = re.fullmatch(r'#{1,5} (.+)', line)
        if heading:
            current = heading[1]
            if current in parts:
                raise ValueError(f'报告标题重复：{current}')
            parts[current] = []
        elif current:
            parts[current].append(line)
    return {key: '\n'.join(lines).strip().splitlines() for key, lines in parts.items()}


def cell_xml(value, header=False, attributes=''):
    tag = 'th' if header else 'td'
    content = '<br/>'.join(escape(line) for line in value.split('<br>'))
    return f'<{tag}{attributes}><p>{content}</p></{tag}>'


def table_xml(lines):
    rows = [[s.strip().replace(r'\|', '|') for s in re.split(r'(?<!\\)\|', line[1:-1])] for line in lines]
    headers = rows[0]
    widths = ''
    if any(len(row) != len(headers) for row in rows):
        raise ValueError('报告表格列数不一致')
    dose_columns = [re.fullmatch(r'(.+) (第\d+剂)', h) for h in headers[1:]]
    if dose_columns and all(dose_columns):
        from itertools import groupby
        groups = [(key, list(items)) for key, items in groupby(dose_columns, key=lambda m: m[1])]
        first = cell_xml(headers[0], True, ' rowspan="2"')
        first += ''.join(cell_xml(group, True, f' colspan="{len(items)}"') for group, items in groups)
        second = ''.join(cell_xml(match[2], True) for match in dose_columns)
        head = f'<tr>{first}</tr><tr>{second}</tr>'
        widths = '<colgroup><col width="140"/>' + '<col width="110"/>' * len(dose_columns) + '</colgroup>'
    else:
        head = '<tr>' + ''.join(cell_xml(h, True) for h in headers) + '</tr>'
    body = ''.join('<tr>' + ''.join(
        cell_xml(v, attributes=' background-color="light-red"' if headers[i]=='是否为潜在信号' and v=='是' else '')
        for i,v in enumerate(row)) + '</tr>' for row in rows[2:])
    return f'<table>{widths}<thead>{head}</thead><tbody>{body}</tbody></table>'


def content_xml(lines, run):
    blocks = []
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if not line.strip():
            continue
        if line.startswith('|'):
            start = i - 1
            while i < len(lines) and lines[i].startswith('|'):
                i += 1
            blocks.append(table_xml(lines[start:i]))
            continue
        image = re.fullmatch(r'!\[([^]]+)\]\(charts/([a-z0-9-]+)\.svg\)', line)
        if image:
            path = run / 'charts' / f'{image[2]}.png'
            if not path.is_file():
                raise ValueError(f'缺少飞书内嵌图 PNG：{path}')
            relative = path.resolve().relative_to(Path.cwd().resolve()).as_posix()
            blocks.append(f'<img path="@./{escape(relative, quote=True)}" caption="{escape(image[1], quote=True)}"/>')
        else:
            blocks.append(f'<p>{escape(line)}</p>')
    return ''.join(blocks)


def build_plan(doc, run, preview=False):
    document_id = doc['document_id']
    if not preview and not SOURCE_ID:
        raise ValueError('请先配置 MONITOR_TEMPLATE_ID')
    if not preview and document_id == SOURCE_ID:
        raise ValueError('须对模板副本生成填写计划')
    root = ET.fromstring('<doc>' + doc['content'] + '</doc>')
    report = sections((run / 'report.md').read_text(encoding='utf-8-sig'))
    headings = {}
    for child in root:
        if re.fullmatch(r'h[1-9]', child.tag):
            key = normalized(child)
            if key in headings:
                raise ValueError(f'模板标题重复：{key}')
            headings[key] = child
    for key in (*SLOTS.values(), '一、基本信息', '二、监查概述', '六、附表'):
        if key not in headings:
            raise ValueError(f'副本缺少模板标题：{key}')
    edits = []

    def edit(node, command, content, label):
        if not node.get('id'):
            raise ValueError(f'缺少飞书块ID：{label}')
        edits.append(dict(block_id=node.get('id'), command=command, content=content, label=label))

    status = json.loads((run / 'manifest.json').read_text(encoding='utf-8-sig'))['status']
    if status == 'test_only_not_for_release':
        dividers = root.findall('hr')
        if len(dividers) != 1:
            raise ValueError('副本中无法定位测试版说明位置')
        edit(dividers[0], 'block_insert_after',
             '<p><b>测试版。CTMS与SAE来源采用不同数据批次，统计结果仅用于流程验证。</b></p>', '测试版说明')

    basic = report.get('一、基本信息', [])
    values = dict(line.split('：', 1) for line in basic if '：' in line)
    for label in METADATA:
        matches = [node for node in root.iter('li') if normalized(node) == label + '：']
        if len(matches) != 1:
            raise ValueError(f'副本中无法唯一定位空白字段：{label}')
        if values.get(label):
            edit(matches[0], 'block_replace', f'<li><b>{escape(label)}</b>：{escape(values[label])}</li>', label)

    overview = dict(line.split('：', 1) for line in report.get('二、监查概述', []) if '：' in line)
    for label in ('数据范围', '数据源来源', '监查方式'):
        matches = [node for node in root.iter('li') if normalized(node) == label + '：']
        if len(matches) != 1:
            raise ValueError(f'副本中无法唯一定位空白字段：{label}')
        if overview.get(label):
            original_label = matches[0].findtext('b', label)
            edit(matches[0], 'block_replace',
                 f'<li><b>{escape(original_label)}</b>：{escape(overview[label])}</li>', label)

    for local, remote in SLOTS.items():
        if report.get(local):
            edit(headings[remote], 'block_insert_after', content_xml(report[local], run), local)
    appendices = [(title, lines) for title, lines in report.items() if re.match(r'^附表\d+', title)]
    if appendices:
        xml = ''.join(f'<h3>{escape(title)}</h3>' + content_xml(lines, run) for title, lines in appendices)
        edit(headings['六、附表'], 'block_insert_after', xml, '附表')
    grade = headings[SLOTS['3.4 3级及以上不良事件情况']]
    pause = run / 'pause-status.json'
    if pause.exists():
        statuses = json.loads(pause.read_text(encoding='utf-8'))
        for key, record in statuses.items():
            if not record['status']:
                continue
            matches = [row for row in root.iter('tr') if len(row.findall('td'))==3 and
                       normalized(row.findall('td')[0]).startswith(key)]
            if len(matches)!=1:
                raise ValueError(f'无法唯一定位暂停标准：{key}')
            cells = matches[0].findall('td')
            state = cells[1].find('p')
            if state is None or normalized(state):
                raise ValueError(f'暂停状态位置不是空白：{key}')
            edit(state,'block_replace',f'<p>{escape(record["status"])}</p>',f'暂停状态：{key}')
            if record.get('evidence'):
                note = cells[2].find('p')
                edit(note,'block_replace',f'<p>{escape(normalized(note))} {escape(record["evidence"])}</p>',f'暂停依据：{key}')
    for paragraph in root.iter('p'):
        if OLD_GRADE_LINK and DOC_BASE.startswith('https://') and any(link.get('href') == OLD_GRADE_LINK for link in paragraph.findall('a')):
            target = f'{DOC_BASE}/{document_id}#{grade.attrib["id"]}'
            content = f'<p>3级及以上不良事件占比详情详见<a href="{escape(target, quote=True)}">3.4节</a></p>'
            edit(paragraph, 'block_replace', content, '暂停标准附注的3.4节链接')
    return {'document_id': document_id, 'revision_id': doc['revision_id'], 'preview_only': preview, 'edits': edits}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fetched', type=Path, required=True)
    parser.add_argument('--run', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--preview', action='store_true')
    args = parser.parse_args()
    fetched = json.loads(args.fetched.read_text(encoding='utf-8-sig'))
    if not fetched.get('ok'):
        raise ValueError('飞书读取失败')
    plan = build_plan(fetched['data']['document'], args.run, args.preview)
    args.out.mkdir()
    for number, edit in enumerate(plan['edits'], 1):
        path = args.out / f'{number:02d}.xml'
        path.write_text(edit.pop('content'), encoding='utf-8')
        edit['file'] = path.as_posix()
    (args.out / 'plan.json').write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
