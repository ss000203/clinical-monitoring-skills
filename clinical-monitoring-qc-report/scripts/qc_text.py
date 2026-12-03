"""Resolve factual placeholders in agent-written report text, without recounting."""
import argparse
import hashlib
import json
import re
from pathlib import Path

TOKEN = re.compile(r'\{\{fact:([^{}]+)\}\}')


def resolve(facts, pointer):
    if not pointer.startswith('/'):
        raise ValueError('事实引用必须使用JSON Pointer绝对路径')
    value = facts
    for part in pointer[1:].split('/'):
        part = part.replace('~1','/').replace('~0','~')
        if isinstance(value,list):
            if not re.fullmatch(r'0|[1-9]\d*',part):
                raise ValueError('列表引用索引无效')
            value=value[int(part)]
        elif isinstance(value,dict):
            value=value[part]
        else:
            raise ValueError('事实引用不是有效路径')
    if value is None:
        raise ValueError(f'引用的数据为空，请删去相应叙述并保留表格空栏：{pointer}')
    if isinstance(value,(dict,list,bool)):
        raise ValueError('事实引用必须指向文字或数字单值')
    return str(value)


def render(text, facts):
    bindings=[]
    def replace(match):
        pointer=match[1].strip()
        value=resolve(facts,pointer)
        bindings.append(dict(pointer=pointer,value=value))
        return value
    output=TOKEN.sub(replace,text)
    if '{{fact:' in output:
        raise ValueError('存在未正确闭合的事实引用')
    return output,bindings


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--facts',required=True)
    parser.add_argument('--draft',required=True)
    parser.add_argument('--out',required=True)
    args=parser.parse_args()
    out=Path(args.out)
    if out.exists():
        raise ValueError('输出文件已存在，请使用新文件路径')
    raw=Path(args.facts).read_bytes()
    output,bindings=render(Path(args.draft).read_text(encoding='utf-8-sig'),json.loads(raw))
    out.write_text(output,encoding='utf-8')
    out.with_suffix(out.suffix+'.facts.json').write_text(json.dumps(dict(facts_sha256=hashlib.sha256(raw).hexdigest(),bindings=bindings),ensure_ascii=False,indent=2),encoding='utf-8')


if __name__=='__main__':
    main()
