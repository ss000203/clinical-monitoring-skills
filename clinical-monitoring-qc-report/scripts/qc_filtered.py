"""Filter source rows while retaining every original column and cell format."""
import hashlib,json
import re
import xml.etree.ElementTree as ET
from zipfile import ZipFile
from pathlib import Path
from qc_normalize import dose


def filter_workbook(source, target, sheet_name, header, selected):
    """Keep cell XML unchanged except coordinates: no numeric/string reserialization."""
    ns='http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    tag=lambda name:'{'+ns+'}'+name
    with ZipFile(source) as archive:
        sheets=ET.fromstring(archive.read('xl/workbook.xml')).find(tag('sheets'))
        if len(sheets)!=1 or sheets[0].get('name')!=sheet_name:
            raise ValueError('筛选导出要求单工作表来源，避免携带未筛选的其他表')
        rid=sheets[0].get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')
        rels=ET.fromstring(archive.read('xl/_rels/workbook.xml.rels'))
        path=next(r.get('Target') for r in rels if r.get('Id')==rid)
        path=path.lstrip('/') if path.startswith('/') else 'xl/'+path
        tree=ET.fromstring(archive.read(path));data=tree.find(tag('sheetData'))
        # Formulas and table objects need a separate reference-remapping policy.
        if tree.find('.//'+tag('f')) is not None or tree.find(tag('tableParts')) is not None:
            raise ValueError('来源含公式或Excel表对象，须先确认筛选后的引用规则')
        available={int(row.get('r')) for row in data}
        if not selected.issubset(available):raise ValueError('筛选记录无法定位到源Excel行')
        positions={original:header+i for i,original in enumerate(sorted(selected),1)}
        for row in list(data):
            original=int(row.get('r'))
            if original>header and original not in selected:data.remove(row)
        for row in data:
            original=int(row.get('r'));index=positions.get(original,original)
            row.set('r',str(index));row.attrib.pop('hidden',None)
            for cell in row:
                if cell.get('r'):cell.set('r',re.sub(r'\d+$',str(index),cell.get('r')))
        merges=tree.find(tag('mergeCells'))
        if merges is not None:
            for merged in list(merges):
                bounds=[int(x) for x in re.findall(r'\d+',merged.get('ref'))]
                if max(bounds)>header:
                    if any(min(bounds)<=r<=max(bounds) for r in selected):
                        raise ValueError('数据行存在合并单元格，须确认筛选后的合并规则')
                    merges.remove(merged)
            merges.set('count',str(len(merges)))
        auto=tree.find(tag('autoFilter'))
        if auto is not None:tree.remove(auto)
        dimension=tree.find(tag('dimension'))
        if dimension is not None:dimension.set('ref',re.sub(r'\d+$',str(header+len(selected)),dimension.get('ref')))
        with ZipFile(target,'w') as output:
            for entry in archive.infolist():
                output.writestr(entry,ET.tostring(tree,encoding='utf-8',xml_declaration=True) if entry.filename==path else archive.read(entry.filename))


def export_filtered(prepared,prepared_dir,out,doses,ae30_role=None):
    out=Path(out);folder=out/'filtered_excel';folder.mkdir(exist_ok=True)
    lg_cov=prepared['coverage'].get('lg_ae',{})
    if ae30_role is None:
        ae30_role='lg_ae'
    # 30-minute AE has one source: the observation listing. A missing or malformed
    # table blocks only that metric; the other filtered workbooks remain available.
    ae30_skip = len(lg_cov.get('tables',[]))!=1 or bool(lg_cov.get('errors'))
    specs=[('screen','screen',lambda r:bool(r['screen'])),('enroll','enroll',lambda r:bool(r['subject'])),
           ('dropout_included','dropout',lambda r:'脱落' in r['kind']),
           ('ae30_included',ae30_role,lambda r:r['minute30']=='是'),
           ('grade3_included','ae',lambda r:r['grade']=='3级'),
           ('sae','sae',lambda r:True),('deviation','deviation',lambda r:True),('violation','violation',lambda r:True)]
    if ae30_skip:
        specs=[s for s in specs if s[0]!='ae30_included']
    specs += [('vaccination:'+d,'vaccination',lambda r,d=d:r['done']=='是' and dose(r['dose'])==d) for d in doses]
    hashes={m['file']:m['sha256'] for m in prepared['manifest']};manifest=[]
    for key,role,include in specs:
        coverage=prepared['coverage'][role]
        if coverage['errors'] or len(coverage['tables'])!=1:raise ValueError(f'{role}来源不完整，不能发布筛选Excel')
        table=coverage['tables'][0];relative=Path(table['file'])
        base=(Path(prepared_dir)/'source_excel').resolve();source=(base/relative).resolve()
        if not source.is_relative_to(base):raise ValueError('源文件路径超出目录')
        if hashlib.sha256(source.read_bytes()).hexdigest()!=hashes[table['file']]:raise ValueError('源Excel已改变')
        selected={ref['row'] for r in prepared['records'][role] if include(r) for ref in r['refs'] if ref['file']==table['file'] and ref['sheet']==table['sheet']}
        header=table['header_row']
        source_rows=sorted(selected)
        file=folder/(key.replace(':','_')+'.xlsx')
        filter_workbook(source,file,table['sheet'],header,selected)
        manifest.append(dict(key=key,role=role,file=file.relative_to(out).as_posix(),source_file=table['file'],source_sheet=table['sheet'],source_rows=source_rows,header_row=header,rows=len(selected),sha256=hashlib.sha256(file.read_bytes()).hexdigest(),link=None))
    (out/'filtered_manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    return manifest


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('--prepared',required=True);p.add_argument('--facts',required=True);p.add_argument('--out',required=True);a=p.parse_args()
    facts=json.loads(Path(a.facts).read_text(encoding='utf-8'))
    export_filtered(json.loads(Path(a.prepared).read_text(encoding='utf-8')),Path(a.prepared).parent,a.out,facts['doses'],(facts.get('ae30_source') or {}).get('role'))
