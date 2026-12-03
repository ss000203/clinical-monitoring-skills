"""Merge same-role xlsx shards into one canonical workbook for the QC pipeline.

The QC report requires exactly one logical source per role. This helper is only
used after `qc_report.prepare` has identified two or more same-role tables with
identical field mappings. It preserves the first source's title/header rows and
copies data rows from every source in deterministic order, with exact-duplicate
rows removed and conflict detection for unique-event roles.
"""
from __future__ import annotations

import hashlib
import shutil
from copy import copy
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.utils import get_column_letter

UNIQUE_KEY_ROLES = {"violation", "deviation"}


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _cell_tuple(row, indices=None):
    if indices is None:
        return tuple(str(cell.value) if cell.value is not None else "" for cell in row)
    return tuple(
        str(row[i - 1].value) if i - 1 < len(row) and row[i - 1].value is not None else ""
        for i in sorted(indices)
    )


def _copy_cell(src, dst):
    dst.value = src.value
    if src.has_style:
        dst.font = copy(src.font)
        dst.fill = copy(src.fill)
        dst.border = copy(src.border)
        dst.alignment = copy(src.alignment)
        dst.protection = copy(src.protection)
    dst.number_format = src.number_format
    dst.hyperlink = src.hyperlink
    dst.comment = src.comment


def _copy_header(ws, tws, header_row):
    for row_index in range(1, header_row + 1):
        tws.row_dimensions[row_index].height = ws.row_dimensions[row_index].height
        for col_index in range(1, ws.max_column + 1):
            _copy_cell(ws.cell(row_index, col_index), tws.cell(row_index, col_index))
    for col_index in range(1, ws.max_column + 1):
        letter = get_column_letter(col_index)
        if letter in ws.column_dimensions:
            tws.column_dimensions[letter].width = ws.column_dimensions[letter].width
    tws.freeze_panes = ws.freeze_panes
    for merged in ws.merged_cells.ranges:
        if merged.max_row <= header_row:
            tws.merge_cells(str(merged))


def _merge_one_role(scan_root, role, tables, out_dir):
    if not tables:
        raise ValueError(f"{role}: 无可合并来源")
    first = tables[0]
    first_path = Path(scan_root) / first["file"]
    if not first_path.exists():
        raise ValueError(f"{role}: 源文件不存在 {first_path}")
    # Validate identical mapped columns across sources.
    base_cols = {k: tuple(sorted(v)) if isinstance(v, list) else v for k, v in first["columns"].items()}
    for table in tables[1:]:
        other_cols = {k: tuple(sorted(v)) if isinstance(v, list) else v for k, v in table["columns"].items()}
        if set(base_cols) != set(other_cols):
            raise ValueError(f"{role}: 分片字段集合不一致，不能自动合并")
    mapped_indices = sorted({v for v in base_cols.values() if isinstance(v, int)})
    if not mapped_indices:
        mapped_indices = None

    sheet_name = first["sheet"]
    header_row = first["header_row"]
    out_file = out_dir / f"{role.replace(':', '_')}.xlsx"
    out_file.parent.mkdir(parents=True, exist_ok=True)

    out = Workbook()
    tws = out.active
    tws.title = sheet_name
    seen = {}
    key_seen = {}
    dedup_removed = 0
    row_counts = {}
    next_row = 1

    for order, table in enumerate(tables):
        path = Path(scan_root) / table["file"]
        wb = load_workbook(path, data_only=False)
        try:
            ws = wb[table["sheet"]]
            if order == 0:
                _copy_header(ws, tws, header_row)
                next_row = header_row + 1
            count = 0
            for row_index in range(header_row + 1, ws.max_row + 1):
                row = [ws.cell(row_index, c) for c in range(1, ws.max_column + 1)]
                mapped = _cell_tuple(row, mapped_indices)
                if not any(mapped):
                    continue
                full = _cell_tuple(row)
                if full in seen:
                    dedup_removed += 1
                    continue
                if role in UNIQUE_KEY_ROLES and "id" in base_cols:
                    key_col = base_cols["id"]
                    key = row[key_col - 1].value if key_col - 1 < len(row) else None
                    if key is not None and str(key).strip():
                        prior = key_seen.get(str(key).strip())
                        if prior is not None and prior != full:
                            raise ValueError(
                                f"{role}: 同一识别键 {key} 在不同分片中值不一致，需人工确认"
                            )
                        key_seen[str(key).strip()] = full
                seen[full] = (table["file"], row_index)
                for col_index in range(1, ws.max_column + 1):
                    _copy_cell(ws.cell(row_index, col_index), tws.cell(next_row, col_index))
                tws.row_dimensions[next_row].height = ws.row_dimensions[row_index].height
                count += 1
                next_row += 1
            row_counts[table["file"]] = count
        finally:
            wb.close()

    out.save(out_file)
    return {
        "role": role,
        "merged_file": out_file.name,
        "sheet": sheet_name,
        "header_row": header_row,
        "sources": [t["file"] for t in tables],
        "source_rows": row_counts,
        "dedup_removed": dedup_removed,
        "merged_sha256": sha256_file(out_file),
    }


def build_merged_input(scan_root, multi_roles, coverage, out_dir):
    """Copy single-source roles and write merged files for multi-source roles."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = []
    for role, cov in coverage.items():
        tables = cov.get("tables", [])
        if role in multi_roles:
            if tables:
                manifest.append(_merge_one_role(scan_root, role, tables, out_dir))
            continue
        for table in tables:
            src = Path(scan_root) / table["file"]
            dst = out_dir / table["file"]
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            manifest.append({
                "role": role,
                "copied_file": table["file"],
                "sha256": sha256_file(dst),
            })
    return manifest
