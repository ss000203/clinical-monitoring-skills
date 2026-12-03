"""Shared input interpretation; preserve raw records outside this layer."""
import re
import unicodedata
from copy import deepcopy


def dose(value):
    value = unicodedata.normalize('NFKC', str(value or '')).strip()
    value = re.sub(r'\s+', '', value)
    match = re.fullmatch(r'(?:第)?([1-9]\d*(?:\.0+)?|[一二三四五六七八九十])(?:剂次|剂|针)?', value)
    if not match:
        return None
    token = match[1]
    return str('一二三四五六七八九十'.index(token) + 1) if token in '一二三四五六七八九十' else token.split('.')[0]


def normalize_records(records):
    normalized = deepcopy(records)
    for role in ('vaccination', 'ae'):
        for row in normalized[role]:
            row['dose'] = dose(row['dose']) or row['dose']
    return normalized


def resolve_group(raw, settings):
    """Return one (specific group, trial part, age) interpretation everywhere."""
    raw = raw.strip()
    definitions = settings.get('group_definitions', {})
    if raw in definitions:
        entry = definitions[raw]
        if not isinstance(entry, dict) or not all(isinstance(entry.get(k), str) and entry[k].strip() for k in ('group', 'part', 'age')):
            raise ValueError('group_definitions每项须有非空group、part、age')
        return tuple(entry[k].strip() for k in ('group', 'part', 'age'))
    code = settings.get('specific_group_mapping', {}).get(raw)
    if not code:
        match = re.match(r'^([1-4][A-E])组[：:]', raw)
        code = match[1] if match else {'3月龄': '4A', '2月龄（第二部分）': '第二部分2月龄'}.get(raw)
    ages = {'1A': '6岁', '2A': '18～24月龄', '2B': '18～24月龄', '4A': '3月龄', '第二部分2月龄': '2月龄', **{f'3{x}': '2月龄' for x in 'ABCDE'}}
    ages.update(settings.get('group_ages', {}))
    part_age = settings.get('group_mapping', {}).get(raw)
    if part_age is not None:
        if not isinstance(part_age, list) or len(part_age) != 2 or not all(isinstance(x, str) and x.strip() for x in part_age):
            raise ValueError('group_mapping须为[部分,年龄]')
        part, age = part_age
    else:
        part, age = ('第二部分' if code == '第二部分2月龄' else '第一部分'), ages.get(code)
    return (code, part, age) if code and age else None
