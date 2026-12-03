"""Preserve entire source workbooks for report links, without re-saving Excel."""
import hashlib,json,shutil
from pathlib import Path


def export_sources(input_dir,prepared,out):
    root=Path(input_dir).resolve();out=Path(out)
    target=out/'source_excel';target.mkdir(exist_ok=True)
    hashes={r['file']:r['sha256'] for r in prepared['manifest']}
    manifest=[]
    for role,coverage in prepared['coverage'].items():
        for item in coverage['tables']:
            relative=item['file'];source=(root/relative).resolve()
            if not source.is_relative_to(root):raise ValueError('源文件路径超出输入目录')
            original=source.read_bytes();digest=hashlib.sha256(original).hexdigest()
            if digest!=hashes[relative]:raise ValueError('原始Excel已改变，必须重新prepare')
            destination=target/relative;destination.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(source,destination)
            if hashlib.sha256(destination.read_bytes()).hexdigest()!=digest:raise ValueError('源Excel复制校验失败')
            manifest.append(dict(role=role,file=relative,copy=destination.relative_to(out).as_posix(),sha256=digest,link=None))
    (out/'source_manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    return manifest


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('--input',required=True);p.add_argument('--prepared',required=True);p.add_argument('--out',required=True)
    args=p.parse_args()
    export_sources(args.input,json.loads(Path(args.prepared).read_text(encoding='utf-8')),args.out)
