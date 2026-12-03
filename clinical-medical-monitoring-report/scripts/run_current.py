"""Current report data pipeline. Test-batch combinations can never be released."""
import argparse
from collections import defaultdict
from datetime import date
import json
import shutil
from pathlib import Path

from analyze import FILES, load, analyze, dump, sha, subject
from sae_source import inspect_source
from report_tables import table


def check_batch(ctms_cutoff, sae_cutoff, test_batch=False):
    if test_batch:
        # User-authorized test composition, not an assertion of common cutoff.
        return 'test_only_not_for_release'
    if not ctms_cutoff or not sae_cutoff:
        raise ValueError('正式运行必须提供CTMS与SAE各自已确认的截止日')
    if date.fromisoformat(ctms_cutoff) != date.fromisoformat(sae_cutoff):
        raise ValueError('CTMS与SAE截止日不同，不能合算正式报告')
    return 'draft_requires_independent_review'


def join_sae(result, source):
    by_id = defaultdict(list)
    for info in result['identities']:
        by_id[info['subject'][1]].append(info)
    linked, issues = [], []
    for row in source['evidence']:
        matches = by_id[row['患者参与者编号']]
        if len(matches) != 1:
            issues.append({'code': 'sae_identity', 'row': row['_row'],
                           'detail': '参与者编号未匹配或跨现场不唯一'})
            continue
        linked.append(dict(row, identity=matches[0]))
    scopes = {(m['scope'], m['site'], m['part'], m['group']): m for m in result['metrics']
              if m['kind'] == 'AE' and m['dose'] == '累计' and m['category'] == '总体'}
    metrics, evidence = [], {}
    for (scope, site, part, group), base in sorted(scopes.items()):
        members = {tuple(i['subject']) for i in result['identities']
                   if (not site or i['site'] == site) and (not part or i['part'] == part)
                   and (not group or i.get('report_group',i['group']) == group)}
        rows = [r for r in linked if tuple(r['identity']['subject']) in members]
        numerator = {tuple(r['identity']['subject']) for r in rows}
        denominator = {tuple(s) for s in result['evidence'][base['id']]['denominator']}
        valid = not source['issues'] and not issues and base['status'] == 'verified' and numerator <= denominator
        identifier = f'S{len(metrics)+1:06d}'
        n, N = len(numerator), len(denominator)
        metrics.append(dict(id=identifier, scope=scope, site=site, part=part, group=group,
                            report_codes=len({r['_report_base'] for r in rows}), pt_rows=len(rows),
                            events=len({r['_report_base'] for r in rows}) if valid else None,
                            n=n, N=N, rate=n/N if valid and N else None,
                            status='verified' if valid else 'review',
                            display=f'{n/N:.1%}（{n}/{N}）' if valid and N else ''))
        evidence[identifier] = {'numerator': sorted(numerator), 'denominator': sorted(denominator),
                                'outside_denominator': sorted(numerator-denominator),
                                'source_rows': [r['_row'] for r in rows]}
    return {'linked': linked, 'metrics': metrics, 'evidence': evidence, 'issues': issues}


def export_current_tables(result, joined, out):
    sections = ['# 数据表草稿', '', '本文件由本批结果生成。测试组合不得用于正式医学结论。']
    sections += ['## SAE：报告、PT与人数分开统计', table(
        ['研究部分', '组别', '报告编码数', 'PT条数', '人数', '发生率（n/N）'],
        [[m['part'], m['group'], m['report_codes'], m['pt_rows'],
          m['n'] if m['status']=='verified' else '', m['display']]
         for m in joined['metrics'] if m['scope']=='组别'])]
    doses = sorted({m['dose'] for m in result['metrics'] if m['dose'] != '累计'}, key=int)
    groups = sorted({(i['part'],i.get('report_group',i['group'])) for i in result['identities']})
    for part, group in groups:
        ar = [m for m in result['metrics'] if m['scope']=='组别' and m['part']==part
              and m['group']==group and m['kind']=='AR' and m['category']=='症状' and m['dose']!='累计']
        names = sorted({m['name'] for m in ar if m['events']})
        lookup = {(m['name'],m['dose']): m for m in ar}
        rows = []
        for name in names:
            rows.append([name]+[lookup[(name,d)]['display'] if (name,d) in lookup
                        and lookup[(name,d)]['status']=='verified' else '' for d in doses])
        sections += [f'## {part} / {group}：分剂次AR',
                     '发生率=该剂有关AR去重人数/该剂实际接种人数。',
                     table(['症状']+[f'第{d}剂 n/N（%）' for d in doses], rows)]
    site_rows = [m for m in result['metrics'] if m['scope'] in {'现场','现场组别'}
                 and m['kind']=='AE' and m['category']=='总体' and m['dose']=='累计']
    sections += ['## 现场AE：总体及各实际组别', table(
        ['范围','现场','部分','组别','例次','人数','发生率'],
        [[m['scope'],m['site'],m['part'],m['group'],
          m['events'] if m['status']=='verified' else '',m['n'] if m['status']=='verified' else '',
          m['display'] if m['status']=='verified' else ''] for m in site_rows])]
    (out/'current-tables.md').write_text('\n\n'.join(sections)+'\n',encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, required=True)
    parser.add_argument('--sae', type=Path, required=True)
    parser.add_argument('--names', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--ctms-cutoff')
    parser.add_argument('--sae-cutoff', required=True)
    parser.add_argument('--test-batch', action='store_true')
    parser.add_argument('--dropout-reviews',type=Path)
    parser.add_argument('--dose-schedule',type=Path)
    parser.add_argument('--questions',type=Path)
    parser.add_argument('--plans',type=Path)
    parser.add_argument('--narrative',type=Path)
    parser.add_argument('--metadata',type=Path)
    parser.add_argument('--expected-ranges',type=Path)
    parser.add_argument('--treatment-map',type=Path)
    args = parser.parse_args()
    status = check_batch(args.ctms_cutoff, args.sae_cutoff, args.test_batch)
    if args.out.exists():
        raise ValueError('请使用新的输出目录，避免覆盖已有证据')
    conflicts = []
    for name in FILES.values():
        stem = Path(name).stem
        if (args.data / f"{stem}.xlsx").exists() and (args.data / f"{stem}.xls").exists():
            conflicts.append(stem)
    if conflicts:
        raise ValueError('同一CTMS表同时存在xlsx与xls，需人工确认后保留唯一来源：' + '、'.join(conflicts))
    args.out.mkdir(parents=True)
    from excel_normalize import normalize_directory, convert_xls_to_xlsx, sha256_file, has_legacy, unsupported_excel_files
    norm_dir = args.out / "_normalized_input"
    norm_manifest = normalize_directory(args.data, norm_dir)
    sae_dst = norm_dir / "SAE.xlsx"
    if args.sae.suffix.lower() == ".xlsx":
        shutil.copy2(args.sae, sae_dst)
        sae_entry = {
            "original_file": str(args.sae), "original_format": "xlsx",
            "canonical_file": "SAE.xlsx", "converter": None, "fidelity": "exact",
            "formula_values_unverified": False,
            "original_sha256": sha256_file(args.sae), "canonical_sha256": sha256_file(sae_dst),
        }
    elif args.sae.suffix.lower() == ".xls":
        sae_entry = convert_xls_to_xlsx(args.sae, sae_dst)
        sae_entry["original_file"] = str(args.sae)
        sae_entry["canonical_file"] = "SAE.xlsx"
    else:
        raise ValueError("SAE 文件必须为 .xlsx 或 .xls")
    norm_manifest["sources"].append(sae_entry)
    norm_manifest["unsupported"].extend(
        {"file": p.relative_to(args.data.resolve()).as_posix(), "reason": "unsupported_excel_format"}
        for p in unsupported_excel_files(args.data)
    )
    (args.out / "normalize_manifest.json").write_text(
        json.dumps(norm_manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    source = inspect_source(sae_dst, args.sae_cutoff)
    tables, manifest = load(norm_dir, include_legacy_sae=False)
    names = json.loads(args.names.read_text(encoding='utf-8-sig'))
    for entry in names.values():
        if not isinstance(entry, dict) or not entry.get('name') or not entry.get('reason') or entry.get('review') not in {'agent-reviewed','monitor-approved'}:
            raise ValueError('名称映射缺少核对依据')
        if 'chart_category' in entry and entry['chart_category'] not in {'局部','感染','全身','其他'}:
            raise ValueError('chart_category须为局部、感染、全身或其他')
    plans=json.loads(args.plans.read_text(encoding='utf-8-sig')) if args.plans else []
    result = analyze(tables, names, plans)
    # No old-SAE zero counts or reconciliation may escape into the new report.
    result['metrics'] = [m for m in result['metrics'] if m['kind'] != 'SAE']
    result['evidence'] = {m['id']: result['evidence'][m['id']] for m in result['metrics']}
    result['summary'].pop('sae_events_with_resolved_latest',None)
    result['summary'].pop('sae_unresolved',None)
    for key in ['sae_events','sae_history','sae_reconciliation']:
        result.pop(key,None)
    from treatment_map import apply_treatment_map
    apply_treatment_map(result,json.loads(args.treatment_map.read_text(encoding='utf-8-sig')) if args.treatment_map else None)
    joined = join_sae(result, source)
    from progress_current import progress_results
    reviews=json.loads(args.dropout_reviews.read_text(encoding='utf-8-sig')) if args.dropout_reviews else []
    schedule=json.loads(args.dose_schedule.read_text(encoding='utf-8-sig')) if args.dose_schedule else None
    progress=progress_results(result,reviews,schedule)
    questions=json.loads(args.questions.read_text(encoding='utf-8-sig')) if args.questions else None
    def valid_question(q):
        return (isinstance(q,dict) and q.get('section') in {'不良事件','合并疫苗','合并用药'}
                and isinstance(q.get('description'),str) and bool(q['description'].strip()))
    if questions is not None and (not isinstance(questions,list) or not all(valid_question(q) for q in questions)):
        raise ValueError('问题清单须为对象数组，每条包含有效 section（不良事件、合并疫苗、合并用药）和非空 description')
    from report_inputs import batch_fingerprint,validate_narrative,validate_metadata
    hashes={k:sha(p) for k,p in [('dropout_reviews',args.dropout_reviews),('dose_schedule',args.dose_schedule),('questions',args.questions),('plans',args.plans),('expected_ranges',args.expected_ranges),('treatment_map',args.treatment_map)] if p}
    import hashlib
    hashes['analysis_rules']=hashlib.sha256(json.dumps({p.name:sha(p) for p in Path(__file__).parent.glob('*.py')},sort_keys=True).encode()).hexdigest()
    expected=json.loads(args.expected_ranges.read_text(encoding='utf-8-sig')) if args.expected_ranges else None
    fingerprint=batch_fingerprint(manifest+[source['source']],sha(args.names),hashes,[args.ctms_cutoff,args.sae_cutoff,status])
    narrative_input=json.loads(args.narrative.read_text(encoding='utf-8-sig')) if args.narrative else None
    prose,prose_issues=validate_narrative(narrative_input,fingerprint)
    metadata=validate_metadata(json.loads(args.metadata.read_text(encoding='utf-8-sig')) if args.metadata else None)
    dump(args.out/'manifest.json', {'status':status,'ctms_cutoff':args.ctms_cutoff,
         'sae_cutoff':args.sae_cutoff,'sources':manifest+[source['source']],
         'batch_fingerprint':fingerprint,
         'optional_inputs':dict(hashes,**{k:sha(p) for k,p in [('narrative',args.narrative),('metadata',args.metadata)] if p}),
         'names_sha256':sha(args.names), 'scripts':{p.name:sha(p) for p in Path(__file__).parent.glob('*.py')}})
    dump(args.out/'progress-results.json',progress)
    dump(args.out/'dropout-review-template.json',progress['dropout_review_template'])
    dump(args.out/'ctms-results.json', result)
    dump(args.out/'sae-results.json', dict(source=source,joined=joined))
    dump(args.out/'narrative-template.json',{'batch_fingerprint':fingerprint,'sections':{}})
    dump(args.out/'review-status.json', {'status':status,'issues':result['issues']+source['issues']+joined['issues']+progress['issues']+prose_issues,
         'pending':['目标环境图形核查','人工医学审核'],
         'omitted_optional_sections':(['监查问题（未提供清单）'] if questions is None else [])+
         [s for s in ['idmc','safety_signal','conclusion'] if s not in prose]})
    export_current_tables(result, joined, args.out)
    from current_charts import export_charts
    charts=export_charts(result, source, joined, args.out, args.test_batch)
    from assemble_report import assemble
    assemble(result,source,joined,progress,charts,args.out,args.test_batch,args.ctms_cutoff,questions,prose,metadata,expected)
    print(json.dumps({'status':status,'linked_pt_rows':len(joined['linked']),
                      'sae_join_issues':len(joined['issues']),'ctms':result['summary']}))


if __name__ == '__main__':
    main()
