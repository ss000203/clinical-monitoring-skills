#!/usr/bin/env python3
"""分级机械检查监查问题描述：区分硬阻断错误（errors）与风格软告警（warnings）；不修改判定或医学内容。"""
import argparse
import json
import re
from pathlib import Path

SUBJECT = re.compile(r'[AB]\d{2,3}|筛选号|筛选:')
CONCRETE = re.compile(
    r'\d{4}[-年]\d{1,2}|\b\d{2}-\d{2}\b|[1-4]级|'
    r'\d+(?:\.\d+)?\s*(?:mg|g|ml|IU|iu|wiu|℃|mm|次|天|月|岁|丸|贴|包|喷|粒|袋|片|支)|'
    r'“(?!(?:是|否|是否[^”]*)$)[^”]{2,}”'
)
REQUEST = re.compile(r'请.{0,16}(?:核实|确认|补充|说明)|核实')
CONTRAST = re.compile(r'但|而|与|对照|另有|同药|未见|早于|晚于|结束后|开始于|无一条|不一致|缺|同时|对应表|仅|实际记录|备注')
VAGUE = re.compile(r'条件不符|请核实数据|数据有误|存在异常|不合理，请核实|有问题')
INTERNAL = re.compile(r'sameId|\brid\b|事件簇|0条记录|通用AE表0条|随访AE表0条|留观AE表0条')
ADDRESS = re.compile(r'中国[^，。；]{0,20}(?:省|市)[^，。；]{0,20}(?:区|县)[^，。；]{0,30}')
TABLE_FULL_NAMES = (
    '通用不良事件一览表', '随访不良事件一览表', '留观不良事件一览表', 'SAE一览表',
    '合并用药一览表', '合并疫苗一览表', '日记卡信息一览表', '联系卡信息一览表',
    '脱落/备注信息一览表', '随访信息统计', '接种信息一览表', '入组信息一览表',
    '知情信息一览表', '入选判定一览表', '方案偏离一览表', '方案违背一览表',
)
TABLE_ALIAS = re.compile(r'通用AE表|随访AE表|留观AE表|AE表|SAE表|合并用药表|合并疫苗表|日记卡表|联系卡表')
CARD_SHORT_NAME = re.compile(r'(?:日记卡|联系卡)(?=（|\(|填|记|中|上)')
COLUMN_LOCATION = re.compile(r'\b[A-Z]{1,3}\d+列\b|\b[A-Z]{1,3}列\b|第\d+列|列名|单元格|工作表[：:]|record_id')
UNIT_CONVERSION = re.compile(r'相当于|折算|约\s*\d+(?:\.\d+)?\s*ml|实际给药量|实际给药剂量|超量|过量')

DEFAULT_BANNED_VAGUE_LABELS = {
    '记录不一致', '数据不一致', '信息不一致', '数据异常', '记录异常',
    '信息异常', '数据有误', '存在问题', '数据有问题',
}
GENERIC_HAS_RECORDS = re.compile(r'(?:0[—\-–]14天|15[—\-–]30天|同剂次|一览表)\s*有记录[。；，]')
CARD_YES_PATTERN = re.compile(r'(?:日记卡信息一览表|联系卡信息一览表)[^。；]*填“(?:是|发生|使用|接种)')
TABLE_EMPTY_PATTERN = re.compile(r'但[^。；]*(?:无记录|无对应|无该剂次)')
INVERTED_CARD_REQUEST = re.compile(r'核实.{0,8}卡片是否漏填')
CONTACT_PHASE_REPLACED = re.compile(r'联系卡信息一览表第\d+剂（15[—\-–]30天）')


def load_catalog(path=None):
    target = Path(path) if path else Path(__file__).resolve().parent.parent / 'references' / 'finding-catalog.json'
    if not target.exists():
        return {}
    return json.loads(target.read_text(encoding='utf-8'))


def extract_label(text):
    head = re.split(r'[：:]', text.strip(), maxsplit=1)[0].strip()
    m = re.match(r'^(?:[AB]\d{2,3}|筛选[:：]?\S+)\s+(.+)$', head)
    return m.group(1).strip() if m else ''


def sentence_count(text):
    return len([s for s in re.split(r'[。！？]', text) if s.strip()])


def request_count(text):
    request_parts = [s for s in re.split(r'[。；]', text) if '请' in s]
    verbs = sum(len(re.findall(r'核实|确认|补充|说明', s)) for s in request_parts)
    return max(verbs, len(request_parts))


def load_findings(path):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    if isinstance(data, dict) and 'sites' in data:
        for site, items in (data.get('sites') or {}).items():
            for item in items:
                yield ','.join(item.get('tasks') or []), {
                    'issue_key': item.get('issue_key', ''),
                    'description': (item.get('fields') or {}).get('问题描述', ''),
                    'site': site,
                }
        return
    decisions = data if isinstance(data, list) else data.get('decisions', [])
    for d in decisions:
        for finding in d.get('findings') or []:
            yield d.get('task_id', ''), finding


def inspect_tiered(description, min_length=45, max_length=150, catalog=None):
    """返回 {'errors': [...], 'warnings': [...]}。errors 阻断交付，warnings 仅提示。"""
    text = (description or '').strip()
    errors, warnings = [], []
    banned = set(DEFAULT_BANNED_VAGUE_LABELS)
    if catalog and catalog.get('banned_vague_labels'):
        banned.update(catalog['banned_vague_labels'])

    if not SUBJECT.search(text):
        errors.append('缺少研究号或筛选号')
    label_text = extract_label(text)
    if label_text in banned:
        errors.append(f'使用了空泛问题标签“{label_text}”，应使用具体细分标签')
    if not CONCRETE.search(text):
        errors.append('缺少具体日期、数值、单位或字段原值')
    if not CONTRAST.search(text):
        errors.append('缺少对照事实')
    if not REQUEST.search(text):
        errors.append('缺少明确核实请求')
    if GENERIC_HAS_RECORDS.search(text):
        errors.append('对照表仅笼统写“有记录”，未列出具体事件/药品/疫苗名称及日期')
    if CARD_YES_PATTERN.search(text) and TABLE_EMPTY_PATTERN.search(text) and INVERTED_CARD_REQUEST.search(text):
        errors.append('核实方向写反：卡片已填“是”而对应表无记录，应核实对应表是否漏录或卡片是否误填')
    if len(text) < min_length:
        warnings.append(f'描述偏短（{len(text)}字，建议≥{min_length}字）')
    if len(text) > max_length:
        errors.append(f'描述过长（{len(text)}字）')
    if VAGUE.search(text):
        errors.append('存在空泛表达')
    if REQUEST.search(text) and request_count(text) > 1:
        errors.append('核实请求可能不止一个，建议拆条')
    if sentence_count(text) > 3:
        errors.append(f'超过3句（{sentence_count(text)}句）')
    if INTERNAL.search(text):
        errors.append('含内部标识或内部计数（sameId/rid/事件簇/0条）')
    if ADDRESS.search(text):
        warnings.append('含完整地址，确认是否为矛盾点')
    if CONTACT_PHASE_REPLACED.search(text):
        warnings.append('联系卡阶段建议保留卡片原始阶段名，避免用“（15—30天）”替代原阶段名')
    if not any(name in text for name in TABLE_FULL_NAMES):
        errors.append('未写明来源表或对照表全称')
    if TABLE_ALIAS.search(text):
        errors.append('使用了表名简称，应改为导出表全称')
    if CARD_SHORT_NAME.search(text):
        errors.append('卡片名称未使用“日记卡信息一览表”或“联系卡信息一览表”全称')
    if re.match(r'^\s*(?:' + '|'.join(re.escape(name) for name in TABLE_FULL_NAMES) + r')', text):
        errors.append('表名不应放在研究号之前')
    for name in TABLE_FULL_NAMES:
        if text.count(name) > 1:
            errors.append('同一表名重复出现：' + name)
    if COLUMN_LOCATION.search(text):
        errors.append('含具体列名位置或内部定位信息')
    if re.search(r'剂量单位错误|单位错误', text) and UNIT_CONVERSION.search(text):
        errors.append('单位错误类问题不应折算剂量或评价实际给药量')
    return {'errors': errors, 'warnings': warnings}


def inspect(description, min_length=45, max_length=150):
    """兼容旧接口：返回 errors + warnings 合并列表。"""
    res = inspect_tiered(description, min_length=min_length, max_length=max_length)
    return res['errors'] + res['warnings']


def main():
    parser = argparse.ArgumentParser(description='分级检查监查问题描述的事实要素与规范性')
    parser.add_argument('decisions', help='复核结果JSON或finalize结果JSON')
    parser.add_argument('--out', default='', help='可选：输出JSON报告路径')
    parser.add_argument('--min-length', type=int, default=45)
    parser.add_argument('--max-length', type=int, default=150)
    parser.add_argument('--strict', action='store_true', help='存在硬错误（errors）时返回非零退出码')
    args = parser.parse_args()

    catalog = load_catalog()
    error_rows, warn_rows, total = [], [], 0
    for task_id, finding in load_findings(args.decisions):
        total += 1
        description = finding.get('description', '')
        res = inspect_tiered(description, args.min_length, args.max_length, catalog=catalog)
        if res['errors']:
            error_rows.append({
                'task_id': task_id, 'issue_key': finding.get('issue_key', ''),
                'description': description, 'errors': res['errors'], 'warnings': res['warnings'],
            })
        elif res['warnings']:
            warn_rows.append({
                'task_id': task_id, 'issue_key': finding.get('issue_key', ''),
                'description': description, 'warnings': res['warnings'],
            })
    result = {
        'checked': total,
        'failed': len(error_rows),
        'warned': len(warn_rows),
        'passed': total - len(error_rows),
        'findings': error_rows,
        'warnings': warn_rows,
    }
    if args.out:
        Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({
        'checked': total, 'failed': len(error_rows), 'warned': len(warn_rows), 'passed': total - len(error_rows)
    }, ensure_ascii=False))
    for row in error_rows[:50]:
        print('[ERROR]', row['task_id'], row['issue_key'], '；'.join(row['errors']))
        print(' ', row['description'])
    for row in warn_rows[:20]:
        print('[WARN]', row['task_id'], row['issue_key'], '；'.join(row['warnings']))
        print(' ', row['description'])
    if len(error_rows) > 50:
        print(f'其余 {len(error_rows) - 50} 条错误见输出报告')
    raise SystemExit(1 if args.strict and error_rows else 0)


if __name__ == '__main__':
    main()
