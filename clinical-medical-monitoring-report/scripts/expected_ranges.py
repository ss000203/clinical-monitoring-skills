"""Reference ranges only. Historical signal conclusions are never reused."""
import re
import unicodedata
from fractions import Fraction


def expected_range(reference, part, group, symptom):
    if not reference: return '不适用'
    # User confirmed the source-labelled 3-month cohort is CTRL; retain its name.
    if part!='第一部分': return '不适用'
    match=re.match(r'^(\d+[A-Z])组',group)
    if group=='3月龄': table_id='11'
    elif match: table_id=reference['group_tables'].get(match[1])
    else: return '不适用'
    if not table_id: return '不适用'
    entry=reference['tables'][table_id]['symptoms'].get(symptom)
    if entry is None: return '不适用'
    value=entry['range_original'].replace('\\~','～')
    return value if value not in {'','—'} else '不适用'


def signal_at_upper_limit(ar, reference):
    if ar['status'] != 'verified' or not ar['N']:
        return '不适用'
    percentages = re.findall(r'(\d+(?:\.\d+)?)\s*%', unicodedata.normalize('NFKC', reference))
    if len(percentages) < 2:
        return '不适用'
    upper = max(map(Fraction, percentages))
    return '是' if Fraction(ar['n'] * 100, ar['N']) >= upper else '否'
