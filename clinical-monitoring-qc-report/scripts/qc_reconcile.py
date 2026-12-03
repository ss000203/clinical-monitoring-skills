"""Cross-check published aggregations before writing report artifacts."""
from collections import defaultdict


def reconcile(result, audit):
    checks = []

    def equal(label, actual, expected):
        if actual != expected:
            raise ValueError(f'自动对账失败：{label}，汇总值{actual!r}，核对值{expected!r}')
        checks.append(dict(check=label, status='passed'))

    grid = result.get('ae_grade_table')
    if grid is not None:
        grouped = defaultdict(list)
        for row in grid:
            grouped[(row['site'], row['dose'])].append(row)
        for site, facts in result['sites'].items():
            for rate in facts.get('ae_rates') or []:
                rows = [r for r in grouped[(site,rate['dose'])] if r['grade']=='全部AE']
                equal(f'{site}/第{rate["dose"]}剂/分组AE人数', sum(r['n'] for r in rows), rate['n'])
                equal(f'{site}/第{rate["dose"]}剂/分组接种人数', sum(r['N'] for r in rows), rate['N'])
                events = [r for r in audit.get('ae_events',{}).values() if r['site']==site and r['dose']==rate['dose']]
                equal(f'{site}/第{rate["dose"]}剂/AE次数', sum(r['events'] for r in rows), len(events))
        by_group = defaultdict(list)
        for row in grid:
            by_group[(row['site'],row['group'],row['dose'])].append(row)
        for key, rows in by_group.items():
            total = next(r for r in rows if r['grade']=='全部AE')
            equal('/'.join(key)+'/分级事件数', sum(r['events'] for r in rows if r['grade']!='全部AE'), total['events'])
            for row in rows:
                if not 0 <= row['n'] <= row['N'] or row['events'] < row['n']:
                    raise ValueError('自动对账失败：AE人数、次数或分母不一致')
    if 'enrollment_groups' not in result['blocked_metrics']:
        for site, facts in result['sites'].items():
            if facts['enrolled'] is not None:
                equal(site+'/具体组入组总数', sum(r['n'] for r in result['site_enrollment'] if r['site']==site), facts['enrolled'])
    return checks
