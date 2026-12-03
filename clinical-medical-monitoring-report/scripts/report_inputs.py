"""Reviewed prose is bound to source content; new data invalidates old prose."""
import hashlib
import json
from datetime import date

SECTIONS={'idmc','safety_signal','conclusion','dose_ar','site_ae'}


def batch_fingerprint(sources, names_hash, optional_hashes, cutoffs):
    payload={'sources':sorted([(r['file'],r['sha256']) for r in sources]),
             'names':names_hash,'inputs':optional_hashes,'cutoffs':cutoffs}
    return hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False).encode('utf-8')).hexdigest()


def validate_narrative(document, fingerprint):
    if document is None: return {},[]
    if not isinstance(document,dict) or document.get('batch_fingerprint')!=fingerprint:
        return {},[{'code':'stale_narrative','detail':'文字依据与本批数据不一致，旧结论未带入报告'}]
    sections=document.get('sections',{})
    if not isinstance(sections,dict) or set(sections)-SECTIONS:
        raise ValueError('医学文字章节键未识别')
    accepted,issues={},[]
    for name,entry in sections.items():
        if not isinstance(entry,dict) or not isinstance(entry.get('text'),str) or not entry['text'].strip():
            raise ValueError('章节文字不能为空')
        refs=entry.get('sources')
        valid_refs=isinstance(refs,list) and bool(refs) and all(isinstance(x,str) and x.strip() for x in refs)
        allowed={'medical-reviewed'} if name in {'idmc','safety_signal','conclusion'} else {'agent-reviewed','medical-reviewed'}
        if not valid_refs or entry.get('review') not in allowed:
            issues.append({'code':'narrative_review','section':name,'detail':'缺来源或相应审核，未填入正文'})
            continue
        accepted[name]=entry['text']
    return accepted,issues


def validate_metadata(document):
    if document is None: return {}
    allowed={'project','protocol_version','report_number','report_date','period','reviewer','previous_period'}
    if not isinstance(document,dict) or set(document)-allowed: raise ValueError('报告元信息包含未知字段')
    if not all(isinstance(v,str) for v in document.values()): raise ValueError('报告元信息必须为字符串')
    if document.get('report_date'): date.fromisoformat(document['report_date'])
    return document
