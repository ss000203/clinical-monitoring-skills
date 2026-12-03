"""Dose progress with reviewed, source-bound dropout assignments."""
import hashlib
import json
from collections import defaultdict
from analyze import subject, valid_dose
from sae_source import vaccination_progress


def dropout_evidence(result):
    groups = defaultdict(list)
    for row in result['source_records']['dropout']:
        if '脱落' in row['脱落/备注类型']:
            groups[subject(row)].append(row)
    output = []
    for key, records in sorted(groups.items()):
        vaccines = [r for r in result['source_records']['vaccination'] if subject(r)==key]
        # Source positions are excluded; moving a row does not change its clinical content.
        clinical = lambda rows: sorted([{k:v for k,v in r.items() if not k.startswith('_')} for r in rows],
                                       key=lambda r:json.dumps(r,ensure_ascii=False,sort_keys=True))
        digest = hashlib.sha256(json.dumps({'dropout':clinical(records),'vaccines':clinical(vaccines)},
                                          ensure_ascii=False,sort_keys=True).encode('utf-8')).hexdigest()
        output.append({'subject':list(key),'evidence_sha256':digest,
            'source_rows':[r['_source'] for r in records],
            'notes':[r['备注说明'] for r in records],
            'completed_doses':sorted({r['剂次'] for r in vaccines if r['是否完成接种']=='是'},key=lambda x:int(x) if valid_dose(x) else 999),
            'first_missed_dose':None,'review':'pending','reason':''})
    return output


def progress_results(result, reviews, schedule=None):
    schedules = {}
    if schedule is not None:
        schedules = schedule.get('groups')
        if not schedule.get('source') or not isinstance(schedules, dict) or not schedules:
            raise ValueError('接种程序需要方案来源与组别剂次映射')
        for group,doses in schedules.items():
            if not group.strip() or not isinstance(doses,list) or not doses or any(type(d) is not int or d<1 for d in doses) or len(set(doses))!=len(doses):
                raise ValueError('接种程序每组须提供唯一的正整数剂次列表')
    current = {tuple(r['subject']):r for r in dropout_evidence(result)}
    approved, issues = {}, []
    seen = set()
    for row in reviews:
        key = tuple(row['subject'])
        if key in seen:
            raise ValueError('脱落核对清单重复受试者')
        seen.add(key)
        actual = current.get(key)
        if actual is None or row.get('evidence_sha256')!=actual['evidence_sha256']:
            issues.append({'code':'dropout_stale_review','subject':key,'detail':'源记录已变化，旧剂次判定失效'})
            continue
        dose = row.get('first_missed_dose')
        if row.get('review') not in {'user-confirmed','monitor-approved'} or not row.get('reason') or type(dose) is not int or dose<1:
            continue
        completed = actual['completed_doses']
        if any(not valid_dose(d) or int(d)>=dose for d in completed):
            issues.append({'code':'dropout_dose_conflict','subject':key,'detail':'排除剂次与已完成接种冲突'})
            continue
        approved[key] = dose
    unresolved = set(current)-set(approved)
    for key in sorted(unresolved):
        issues.append({'code':'dropout_unreviewed','subject':key,'detail':'脱落影响剂次待核实'})
    groups = defaultdict(set)
    for info in result['identities']:
        groups[(info['site'],info['part'],info['group'])].add(tuple(info['subject']))
    recorded_doses = {r['剂次'] for r in result['source_records']['vaccination'] if valid_dose(r['剂次'])}
    planned_doses = {str(d) for doses in schedules.values() for d in doses}
    all_doses = sorted(recorded_doses | planned_doses | {'1','2','3','4'},key=int)
    output = []
    identity_bad = any(i['code'] in {'identity','vaccination'} for i in result['issues'])
    for (site,part,group), members in sorted(groups.items()):
        vaccines = [r for r in result['source_records']['vaccination'] if subject(r) in members]
        observed = {r['剂次'] for r in vaccines}
        for dose in all_doses:
            record = dict(site=site,part=part,group=group,dose=dose,enrolled=len(members),
                          n=None,N=None,fraction=None,status='review',expected_ids=[],excluded_ids=[])
            actual = {subject(r) for r in vaccines if r['剂次']==dose and r['是否完成接种']=='是'}
            scheduled = schedules.get(group)
            if scheduled is not None and int(dose) not in scheduled:
                if actual:
                    issues.append({'code':'progress_conflict','site':site,'group':group,'dose':dose,
                                   'detail':'方案不适用剂次存在已接种记录'})
                else:
                    record['status']='not_applicable'
            elif dose not in observed and scheduled is None:
                record['status']='no_dose_records'
            elif not identity_bad and (dose=='1' or not members & unresolved):
                try:
                    record.update(vaccination_progress(members,actual,{k:v for k,v in approved.items() if k in members},int(dose)))
                    record['status']='verified'
                except ValueError as exc:
                    issues.append({'code':'progress_conflict','site':site,'group':group,'dose':dose,'detail':str(exc)})
            output.append(record)
    counts = {'total':len(current), 'before_first':sum(d==1 for d in approved.values()) if not unresolved else None}
    if any(not all(k) or k not in set().union(*groups.values()) for k in current):
        counts = {'total':None, 'before_first':None}
    return {'rows':output,'issues':issues,'dropout_counts':counts,
            'schedule_source':schedule.get('source') if schedule else None,'dropout_review_template':list(current.values())}
