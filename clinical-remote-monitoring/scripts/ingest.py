"""Layer 1 (Ingest & Normalization): Excel parsing, role detection, deduplication, and authoritative site resolution."""
import datetime as dt
import hashlib
import json
import posixpath
import re
from collections import defaultdict
from pathlib import Path
from zipfile import ZipFile
import xml.etree.ElementTree as ET

NS = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
REL = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'

SCHEMAS = {
    'ae': ('通用不良事件一览表', ['研究号', '不良事件的ID', '不良事件类型', '征集性症状/体征', '非征集性不良事件/SAE/AESI名称', '开始日期', '结束日期', '转归', '严重程度', '治疗情况', '相关性', '发生剂次', '发生阶段', '最高体温（℃）', '最大直径（mm）', '发生频率（次/天）', '是否为严重不良事件（SAE）', 'SAE发生日期', 'SAE结束日期', 'SAE分类', '详细描述', '备注']),
    'med': ('合并用药一览表', ['研究号', '相关不良事件编号', '药物通用名称', '开始日期', '结束日期', '是否持续', '适应症', '给药途径', '剂量/次', '频次（次/天）', '备注']),
    'vac': ('接种信息一览表', ['研究号', '剂次', '是否完成接种', '接种时间']),
    'history': ('既往病史一览表', ['研究号', '是否有既往病史', '疾病名称', '开始日期', '结束日期', '备注']),
    'prior_med': ('既往用药一览表', ['研究号', '是否有既往用药史', '药物通用名称', '用药原因', '剂量/次', '频次（次/天）', '用药开始日期', '用药结束日期', '备注']),
    'enrol': ('入组信息一览表', ['研究号', '研究现场']),
    'sae_context': ('SAE一览表', ['研究号', 'sameId', '报告类型', '报告时间', 'SAE的医学术语（诊断）', '合并疾病', 'SAE发生时间', 'SAE结束日期']),
    'icf': ('知情信息一览表', ['研究号', '出生日期', '签署人', '其他，请描述', '是否需要委托书', '被委托人姓名', '签署人是否有疑问', '疑问的内容', '研究者的答复', '知情同意书的签署时间']),
    'rxpd': ('入选判定一览表', ['阶段', '事项']),
    'note': ('脱落/备注信息一览表', ['备注说明']),
    'deviation': ('方案偏离一览表', ['偏离事件描述', '偏离发生日期']),
    'violation': ('方案违背一览表', ['违背事件描述', '违背发生日期']),
    'cvac': ('合并疫苗一览表', ['发生剂次', '阶段', '疫苗名称', '疫苗类型', '接种途径', '接种剂量', '接种日期']),
    'fu': ('随访信息统计', ['节点', '随访方式', '其他随访方式', '随访对象', '访视日期', '通话时间', '随访地点', '备注', '随访人']),
    'fae': ('随访不良事件一览表', ['开始日期', '症状', '其他症状', '详细描述/诊断', '剂次']),
    'obs_ae': ('留观不良事件一览表', ['发生剂次', '开始日期', '征集性症状/体征', '非征集性不良事件/SAE/AESI名称']),
    'diary': ('日记卡信息一览表', ['剂次', '是否回收日记卡', '是否发生不良事件', '是否使用合并用药', '是否接种其他疫苗']),
    'lxk': ('联系卡信息一览表', ['剂次', '阶段', '是否回收联系卡', '是否发生不良事件', '是否使用合并用药', '是否接种其他疫苗']),
}

RULES = {
    '01': 'AE信息完整性与术语', '02': 'AE日期与转归', '03': '发生剂次与阶段', '04': 'AE分级',
    '05': '相关性', '06': 'AE重复', '07': '病史加重', '08': 'SAE字段一致性',
    '09': '用药完整准确与安全性', '10': '用药关联与时间', '11': '治疗与用药', '12': '用药重复',
    '13': '知情签署人与疑问答复', '14': '入选原因与排除项一致性', '15': '备注偏离违背归属与描述一致',
    '16': '合并疫苗信息质量', '17': 'AE与SAE跨表完整性', '18': '随访方式逻辑',
    '19': '日记卡跨表对应', '20': '联系卡跨表对应',
}

CROSS_ROLES = ('icf', 'rxpd', 'note', 'deviation', 'violation', 'cvac', 'fu', 'fae', 'obs_ae', 'diary', 'lxk')
SYM_CLASSES = (
    ('发热', ('发热', '体温', '℃', '发烧')),
    ('咳嗽', ('咳嗽', '咳')),
    ('腹泻', ('腹泻', '稀便', '水样便')),
    ('皮疹', ('皮疹', '红疹', '疹')),
    ('红肿', ('红晕', '红肿', '肿胀', '硬结', '压痛')),
    ('呕吐', ('呕吐',)),
    ('流涕', ('流涕', '鼻塞')),
)


def dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def digest(value):
    return hashlib.sha256(dump(value).encode('utf-8')).hexdigest()


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')


def label(value):
    return re.sub(r'^\d+[.、]\s*', '', str(value).strip())


def number(value):
    try:
        v = float(value)
        return v if v == v and abs(v) != float('inf') else None
    except (ValueError, TypeError):
        return None


def day(value):
    value = str(value).strip()
    if not re.fullmatch(r'\d{4}[-/]\d{1,2}[-/]\d{1,2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?', value):
        return None
    try:
        return dt.datetime.fromisoformat(value.replace('/', '-')).date()
    except ValueError:
        return None


def event_name(r):
    f = r['fields']
    kind = label(f.get('不良事件类型', ''))
    if kind == '征集性不良事件':
        return f.get('征集性症状/体征', '')
    if kind == '非征集性不良事件':
        return f.get('非征集性不良事件/SAE/AESI名称', '')
    return ''


def sym_class(text):
    for name, keywords in SYM_CLASSES:
        if any(k in text for k in keywords):
            return name
    return '其他'


def trusted_fields(record, names):
    """Do not make deterministic exclusions from formula cells or unverified cell values."""
    src = record.get('source', {})
    columns = src.get('columns', {})
    cells = src.get('cells', {})
    return all(not cells.get(columns.get(name, ''), {}).get('error') for name in names)


def xlsx_sheets(path):
    """Read all cells with provenance; do not evaluate formulas or invent dates."""
    with ZipFile(path) as z:
        workbook = ET.fromstring(z.read('xl/workbook.xml'))
        rels = {
            e.get('Id'): e.get('Target')
            for e in ET.fromstring(z.read('xl/_rels/workbook.xml.rels'))
            if e.get('TargetMode') != 'External'
        }
        strings = []
        if 'xl/sharedStrings.xml' in z.namelist():
            strings = [
                ''.join(t.text or '' for t in si.findall('.//s:t', NS))
                for si in ET.fromstring(z.read('xl/sharedStrings.xml'))
            ]
        date_styles = set()
        if 'xl/styles.xml' in z.namelist():
            styles = ET.fromstring(z.read('xl/styles.xml'))
            formats = {int(e.get('numFmtId')): e.get('formatCode', '') for e in styles.findall('s:numFmts/s:numFmt', NS)}
            for i, xf in enumerate(styles.findall('s:cellXfs/s:xf', NS)):
                fmt = int(xf.get('numFmtId', '0'))
                custom = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', '', formats.get(fmt, '')).lower()
                if fmt in range(14, 23) or (re.search('[yd]', custom) and 'm' in custom):
                    date_styles.add(i)
        props = workbook.find('s:workbookPr', NS)
        epoch = dt.datetime(1904, 1, 1) if props is not None and props.get('date1904') in ('1', 'true') else dt.datetime(1899, 12, 30)
        for sheet in workbook.findall('s:sheets/s:sheet', NS):
            target = rels[sheet.get(REL)]
            member = target.lstrip('/') if target.startswith('/') else posixpath.normpath('xl/' + target)
            rows = []
            for row in ET.fromstring(z.read(member)).findall('s:sheetData/s:row', NS):
                cells = {}
                for cell in row.findall('s:c', NS):
                    v = cell.find('s:v', NS)
                    raw = v.text or '' if v is not None else ''
                    text = raw
                    kind = cell.get('t', '')
                    if kind == 's':
                        text = strings[int(raw)]
                    elif kind == 'inlineStr':
                        text = ''.join(t.text or '' for t in cell.findall('.//s:t', NS))
                    error = ''
                    if cell.find('s:f', NS) is not None:
                        error = 'formula_requires_verified_values'
                    if kind == 'e':
                        error = 'excel_error'
                    if raw and int(cell.get('s', '0')) in date_styles and kind in ('', 'n'):
                        try:
                            value = epoch + dt.timedelta(days=float(raw))
                            text = value.isoformat(sep=' ', timespec='seconds') if value.time() != dt.time() else value.date().isoformat()
                        except (ValueError, OverflowError):
                            error = 'invalid_excel_date'
                    cells[re.sub(r'\d', '', cell.get('r'))] = {'value': text.strip(), 'raw': raw, 'error': error}
                rows.append((int(row.get('r')), cells))
            yield sheet.get('name'), rows


def load_data(root):
    root = Path(root)
    records, inventory, limits = [], [], []
    roles = defaultdict(list)
    for path in sorted(root.rglob('*.xlsx')):
        if path.name.startswith('~$'):
            continue
        relpath = path.relative_to(root).as_posix()
        item = {'file': relpath, 'sheets': []}
        inventory.append(item)
        try:
            item['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
            for sheet, rows in xlsx_sheets(path):
                info = {'sheet': sheet, 'status': 'out_of_scope'}
                item['sheets'].append(info)
                titles = {c['value'] for _, cells in rows[:5] for c in cells.values()}
                identified = [role for role, (title, _) in SCHEMAS.items() if title in titles]
                if not identified:
                    continue
                if len(identified) != 1:
                    raise ValueError('ambiguous_sheet_role')
                role = identified[0]
                header = next(((rn, cells) for rn, cells in rows[:10] if '研究号' in {c['value'] for c in cells.values()}), None)
                if header is None:
                    raise ValueError('header_not_found:' + role)
                hr, headers = header
                missing = sorted(set(SCHEMAS[role][1]) - {c['value'] for c in headers.values()})
                if missing:
                    limits.append({'type': 'missing_columns', 'role': role, 'file': relpath, 'sheet': sheet, 'fields': missing})
                roles[role].append((relpath, sheet))
                info.update(role=role, status='read', header_row=hr, missing_columns=missing, count=0, excluded=[])
                for rn, cells in rows:
                    if rn <= hr:
                        continue
                    nonempty = [c['value'] for c in cells.values() if c['value']]
                    if not nonempty or (len(nonempty) == 1 and re.match(r'^合计\s*[:：]', nonempty[0])):
                        info['excluded'].append(rn)
                        continue
                    fields, columns, originals = {}, {}, {}
                    for col, h in headers.items():
                        name = h['value']
                        if not name:
                            continue
                        key = name if name not in fields else name + '@' + col
                        cell = cells.get(col, {'value': '', 'raw': '', 'error': ''})
                        fields[key] = cell['value']
                        columns[key] = col
                        originals[col] = cell
                        if cell['error']:
                            limits.append({'type': cell['error'], 'file': relpath, 'sheet': sheet, 'cell': col + str(rn)})
                    rid = digest([role, relpath, sheet, rn])[:20]
                    records.append({
                        'rid': rid, 'role': role, 'subject': fields.get('研究号', ''),
                        'fields': fields,
                        'source': {'file': relpath, 'sheet': sheet, 'row': rn, 'columns': columns, 'cells': originals},
                        'missing_columns': missing,
                    })
                    info['count'] += 1
        except Exception as exc:
            limits.append({'type': 'read_failure', 'file': relpath, 'error': str(exc)})
    by_sheet = defaultdict(list)
    for r in records:
        by_sheet[(r['role'], r['source']['file'], r['source']['sheet'])].append(r)
    seen_signatures, duplicate_rids = {}, set()
    for (role, file, sheet), rows in sorted(by_sheet.items()):
        signature = digest(sorted(dump(r['fields']) for r in rows))
        key = (role, signature)
        if key in seen_signatures:
            duplicate_rids.update(r['rid'] for r in rows)
            limits.append({
                'type': 'duplicate_role_sheet_ignored', 'role': role, 'file': file, 'sheet': sheet,
                'duplicate_of': seen_signatures[key], 'records': len(rows),
            })
        else:
            seen_signatures[key] = {'file': file, 'sheet': sheet}
    if duplicate_rids:
        records = [r for r in records if r['rid'] not in duplicate_rids]
    for role in SCHEMAS:
        if role not in roles and role != 'sae_context':
            limits.append({'type': 'missing_table', 'role': role})
        if len(roles[role]) > 1:
            limits.append({'type': 'multiple_role_sheets_require_confirmation', 'role': role, 'sources': roles[role]})
    return records, inventory, limits


def resolve_subject_site(subject, group, limits):
    """Authoritative site resolution: prefer 入组信息一览表, flag any cross-table site or registration conflict."""
    regs = {r['fields'].get('登记号') for rr in group.values() for r in rr if r['fields'].get('登记号')}
    enrol_sites = {
        r['fields'].get(k)
        for r in group.get('enrol', [])
        for k in ('研究现场', '现场', '现场名称')
        if r['fields'].get(k)
    }
    all_sites = {
        r['fields'].get(k)
        for rr in group.values()
        for r in rr
        for k in ('研究现场', '现场', '现场名称')
        if r['fields'].get(k)
    }
    conflict = len(regs) > 1 or len(enrol_sites) > 1 or len(all_sites) > 1
    if conflict:
        limits.append({
            'type': 'subject_identity_conflict',
            'subject': subject,
            'registrations': sorted(regs),
            'enrol_sites': sorted(enrol_sites),
            'sites': sorted(all_sites),
        })
    if not conflict:
        site = next(iter(enrol_sites)) if len(enrol_sites) == 1 else (next(iter(all_sites)) if len(all_sites) == 1 else '')
    else:
        site = ''
    return site, conflict
