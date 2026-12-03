"""Read the supplied coded SAE listing; report counts are not SAE event counts."""
import argparse
from collections import Counter, defaultdict
from datetime import date, datetime
import hashlib
import json
from pathlib import Path
import re

import openpyxl

REQUIRED = ['报告编码', '患者参与者编号', '事件不良事件术语PT',
            '事件不良事件术语PT编码', '事件不良事件术语SOC',
            '事件不良事件术语SOC编码', '事件发生时间']


def inspect_source(path, cutoff):
    cutoff = date.fromisoformat(cutoff)
    path = Path(path)
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    book = openpyxl.load_workbook(path, data_only=False)
    try:
        sheet = book['Linelisting']
        headers = [str(c.value).strip() if c.value is not None else '' for c in sheet[1]]
        if len(set(headers)) != len(headers) or not set(REQUIRED) <= set(headers):
            raise ValueError('SAE表缺少必要字段或存在重复表头')
        rows, issues = [], []
        for cells in sheet.iter_rows(min_row=2):
            if all(c.value is None for c in cells):
                continue
            if any(c.data_type == 'f' for c in cells):
                raise ValueError(f'SAE第{cells[0].row}行含公式，需提供确定值')
            row = {h: c.value for h, c in zip(headers, cells)}
            row['_row'] = cells[0].row
            for key in REQUIRED:
                if row[key] is None or not str(row[key]).strip():
                    issues.append({'row': row['_row'], 'code': 'missing', 'field': key})
            for key in ['报告编码', '患者参与者编号']:
                if not isinstance(row[key], str):
                    issues.append({'row': row['_row'], 'code': 'identifier_not_text', 'field': key})
            code = str(row['报告编码'] or '').strip()
            match = re.fullmatch(r'(.+?)\((\d+(?:\.\d+)*)\)', code)
            row['_report_base'] = match[1] if match else code
            row['_version'] = match[2] if match else None
            if not match:
                issues.append({'row': row['_row'], 'code': 'unrecognized_report_version'})
            occurred = row['事件发生时间']
            try:
                day = occurred.date() if isinstance(occurred, datetime) else (
                    occurred if isinstance(occurred, date) else date.fromisoformat(str(occurred)))
                if day > cutoff:
                    issues.append({'row': row['_row'], 'code': 'after_cutoff'})
            except (ValueError, TypeError):
                issues.append({'row': row['_row'], 'code': 'invalid_event_date'})
            rows.append(row)
    finally:
        book.close()
    if hashlib.sha256(path.read_bytes()).hexdigest() != before:
        raise ValueError('读取期间源文件发生变化，请重新导出后运行')
    reports = defaultdict(list)
    for row in rows:
        reports[row['_report_base']].append(row)
    for code, items in reports.items():
        if len({r['_version'] for r in items}) > 1:
            issues.append({'report': code, 'code': 'multiple_versions',
                           'rows': [r['_row'] for r in items]})
        if len({r['患者参与者编号'] for r in items}) > 1:
            issues.append({'report': code, 'code': 'conflicting_subjects'})
        seen = set()
        for r in items:
            key = (r['_version'], r['事件不良事件术语PT编码'], str(r['事件发生时间']))
            if key in seen:
                issues.append({'row': r['_row'], 'code': 'possible_duplicate_pt'})
            seen.add(key)
    for name, code in [('事件不良事件术语PT', '事件不良事件术语PT编码'),
                       ('事件不良事件术语SOC', '事件不良事件术语SOC编码')]:
        names = defaultdict(set)
        for r in rows:
            names[str(r[code])].add(r[name])
        for value, labels in names.items():
            if len(labels) > 1:
                issues.append({'code': 'code_name_conflict', 'field': code, 'value': value})
    pt_soc = defaultdict(set)
    for r in rows:
        pt_soc[str(r['事件不良事件术语PT编码'])].add(str(r['事件不良事件术语SOC编码']))
    if any(len(values) > 1 for values in pt_soc.values()):
        issues.append({'code': 'pt_soc_conflict'})
    soc = Counter((str(r['事件不良事件术语SOC编码']), r['事件不良事件术语SOC']) for r in rows)
    return {
        'source': {'file': path.name, 'sheet': 'Linelisting', 'sha256': before,
                   'cutoff': cutoff.isoformat(), 'cutoff_basis': 'caller_supplied'},
        'counts': {'raw_pt_rows': len(rows), 'report_codes': len(reports),
                   'distinct_participant_ids': len({r['患者参与者编号'] for r in rows if r['患者参与者编号']}),
                   'sae_event_count': len(reports) if not issues else None},
        'soc_composition': [] if issues else [
            {'code': code, 'name': name, 'pt_rows': n, 'denominator_pt_rows': len(rows),
             'fraction': n / len(rows)}
            for (code, name), n in sorted(soc.items(), key=lambda x: (-x[1], x[0][0]))],
        'issues': issues,
        'status': 'source_check_only_not_report_release',
        'event_rule': '当前项目已确认：一个无版本号报告编码对应一次SAE，多PT保留；导出保留最新版本',
        'pending': ['受试者编号与现场及分组名册唯一关联', '同截止日CTMS接种分母', '本批输入完整性核对'],
        'evidence': [dict({k: r[k] for k in ['_row', '_report_base', '_version',
                     '患者参与者编号', '事件不良事件术语PT', '事件不良事件术语PT编码',
                     '事件不良事件术语SOC', '事件不良事件术语SOC编码']},
                     **{k: str(r.get(k) or '') for k in ['事件原始描述','事件发生时间','事件结束时间',
                         '报告者评估结果','事件严重性标准','事件转归','给药方案开始日期','给药方案结束日期',
                         '首次给药至发生反应的间隔时间','末次给药至发生反应的间隔时间']}) for r in rows],
    }


def vaccination_progress(enrolled, vaccinated, first_missed_dose, dose):
    """Use reviewed first-unowed-dose assignments, never infer from final dropout totals.

    first_missed_dose maps subject IDs to the first dose no longer owed due to dropout.
    Its completeness must be checked by the caller against the dropout register.
    """
    if type(dose) is not int or dose < 1:
        raise ValueError('剂次必须为正整数')
    if any(type(d) is not int or d < 1 for d in first_missed_dose.values()):
        raise ValueError('脱落影响的首个剂次必须经核实且为正整数')
    enrolled, vaccinated = set(enrolled), set(vaccinated)
    if not vaccinated <= enrolled or not set(first_missed_dose) <= enrolled:
        raise ValueError('接种或脱落名单包含未入组受试者')
    # First-dose withdrawals no longer owe the first dose, so they are excluded from the first-dose denominator too.
    excluded = {s for s, d in first_missed_dose.items() if d <= dose}
    expected = enrolled - excluded
    if not vaccinated <= expected:
        raise ValueError('接种名单与该剂脱落排除名单冲突')
    return {'n': len(vaccinated), 'N': len(expected),
            'fraction': len(vaccinated) / len(expected) if expected else None,
            'expected_ids': sorted(expected), 'excluded_ids': sorted(excluded)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sae', type=Path, required=True)
    parser.add_argument('--cutoff', required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        raise ValueError('请使用新的输出目录')
    result = inspect_source(args.sae, args.cutoff)
    args.out.mkdir(parents=True)
    (args.out / 'sae-source-check.json').write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'counts': result['counts'], 'issues': len(result['issues'])}))


if __name__ == '__main__':
    main()
