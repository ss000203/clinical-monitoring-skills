"""Explicit second-part allocation only; never infer treatment from narratives."""
from analyze import metric,subject


def apply_treatment_map(result, document):
    if document is None: return
    if not isinstance(document,dict) or document.get('review') not in {'user-confirmed','monitor-approved'} or not document.get('source'):
        raise ValueError('治疗组清单需真实来源及用户/监查人员确认')
    expected={tuple(i['subject']) for i in result['identities'] if i['part']=='第二部分'}
    mapped={}
    for row in document.get('subjects',[]):
        if not isinstance(row,dict) or not all(isinstance(row.get(k),str) and row[k].strip() for k in ['site','subject','treatment']):
            raise ValueError('治疗组记录需现场、研究号及治疗名称')
        key=(row['site'],row['subject'])
        if key in mapped: raise ValueError('治疗组清单存在重复研究号')
        if row['treatment'] not in {'CTRL','NS'}: raise ValueError('治疗组仅支持明确的CTRL或NS')
        mapped[key]=row['treatment']
    if set(mapped)!=expected: raise ValueError('治疗组清单必须完整且仅覆盖第二部分入组受试者')
    for info in result['identities']:
        if tuple(info['subject']) in mapped:
            info['treatment']=mapped[tuple(info['subject'])]
            info['report_group']='第二部分 '+info['treatment']
    # Recalculate all second-part group metrics from events and denominator lists.
    originals=[m for m in result['metrics'] if m['scope']=='组别' and m['part']=='第二部分']
    if len({m['group'] for m in originals})>1:
        raise ValueError('第二部分原始组别结构变化，需重新核对分层')
    result['metrics']=[m for m in result['metrics'] if m not in originals]
    for treatment in sorted(set(mapped.values())):
        members={k for k,v in mapped.items() if v==treatment}
        for original in originals:
            denominator={tuple(s) for s in result['evidence'][original['id']]['denominator']} & members
            sources={s for ss in result['evidence'][original['id']]['event_sources'] for s in ss}
            events=[e for e in result['ae_events'] if e['_source'] in sources and subject(e) in members]
            m=metric(events,denominator,original['status']!='verified')
            identifier=f'T{len(result["metrics"])+1:06d}'
            result['evidence'][identifier]=m
            row=dict(original,id=identifier,group='第二部分 '+treatment)
            row.update({k:m[k] for k in ['events','n','N','rate','display','status']})
            result['metrics'].append(row)
    result['treatment_map_source']=document['source']
