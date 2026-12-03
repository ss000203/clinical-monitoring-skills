"""Normalize legacy .xls inputs to .xlsx at the boundary of each clinical skill.

This module intentionally contains no business/role logic. It converts files and
records an audit mapping between original and canonical paths so downstream
xlsx-only readers can stay unchanged.
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path
from datetime import datetime, date

OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
EXCEL_EXTENSIONS = {".xlsx", ".xls"}
UNSUPPORTED_EXCEL_EXTENSIONS = {".xlsm", ".xlsb", ".xltx", ".xltm", ".xlam", ".xlt"}


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _is_ole(path: Path) -> bool:
    with path.open("rb") as fh:
        return fh.read(8).startswith(OLE_MAGIC)


def list_excel_files(root: Path):
    root = Path(root)
    for path in sorted(root.rglob("*")):
        if path.name.startswith("~$"):
            continue
        if path.suffix.lower() in EXCEL_EXTENSIONS:
            yield path


def has_legacy(root) -> bool:
    return any(p.suffix.lower() == ".xls" for p in list_excel_files(root))


def unsupported_excel_files(root):
    return sorted(
        p for p in Path(root).rglob("*")
        if p.name.startswith("~$") is False and p.suffix.lower() in UNSUPPORTED_EXCEL_EXTENSIONS
    )


def _find_soffice():
    found = shutil.which("soffice")
    if found:
        return found
    for candidate in (
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
        "/usr/bin/soffice",
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
    ):
        if Path(candidate).exists():
            return candidate
    return None


_EXCEL_COM_WORKER = r"""
import sys
import pythoncom
import win32com.client

src, dst = sys.argv[1], sys.argv[2]
pythoncom.CoInitialize()
app = None
try:
    app = win32com.client.DispatchEx('Excel.Application')
    app.DisplayAlerts = False
    app.Visible = False
    app.AskToUpdateLinks = False
    try:
        app.AutomationSecurity = 3  # msoAutomationSecurityForceDisable
    except Exception:
        pass
    wb = app.Workbooks.Open(src, ReadOnly=True, UpdateLinks=0)
    try:
        wb.SaveAs(dst, FileFormat=51)  # xlOpenXMLWorkbook
    finally:
        wb.Close(SaveChanges=False)
finally:
    if app is not None:
        try:
            app.Quit()
        except Exception:
            pass
    pythoncom.CoUninitialize()
"""


def _convert_libreoffice(src: Path, dst: Path) -> bool:
    soffice = _find_soffice()
    if not soffice:
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [soffice, "--headless", "--convert-to", "xlsx", "--outdir", str(dst.parent), str(src)],
        timeout=300, capture_output=True,
    )
    if result.returncode != 0:
        return False
    produced = dst.parent / (src.stem + ".xlsx")
    if produced != dst and produced.exists():
        if dst.exists():
            dst.unlink()
        shutil.move(str(produced), str(dst))
    return dst.exists()


def _convert_excel_com(src: Path, dst: Path) -> bool:
    try:
        import importlib.util
        if importlib.util.find_spec("win32com") is None:
            return False
    except Exception:
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [sys.executable, "-c", _EXCEL_COM_WORKER, str(src), str(dst)],
        timeout=300, capture_output=True,
    )
    return result.returncode == 0 and dst.exists()


def _xlrd_cell_value(cell, book):
    import xlrd
    if cell.ctype == xlrd.XL_CELL_DATE:
        return xlrd.xldate_as_datetime(cell.value, book.datemode)
    if cell.ctype == xlrd.XL_CELL_NUMBER:
        value = cell.value
        if isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
            return int(value)
        return value
    if cell.ctype == xlrd.XL_CELL_TEXT:
        return str(cell.value)
    if cell.ctype == xlrd.XL_CELL_BOOLEAN:
        return bool(cell.value)
    if cell.ctype == xlrd.XL_CELL_ERROR:
        return None
    return None


_HORIZ = {1: "general", 2: "left", 3: "center", 4: "right", 5: "fill", 6: "justify", 7: "centerContinuous"}
_VERT = {1: "top", 2: "center", 3: "bottom", 4: "justify", 5: "distributed"}
_BORDER = {
    0: None, 1: "thin", 2: "medium", 3: "dashed", 4: "dotted", 5: "thick",
    6: "double", 7: "hair", 8: "mediumDashed", 9: "dashDot", 10: "mediumDashDot",
    11: "dashDotDot", 12: "mediumDashDotDot", 13: "slantDashDot",
}
_FILL = {
    0: None, 1: "solid", 2: "mediumGray", 3: "darkGray", 4: "lightGray",
    5: "darkHorizontal", 6: "darkVertical", 7: "darkDown", 8: "darkUp",
    9: "darkGrid", 10: "darkTrellis", 11: "lightHorizontal", 12: "lightVertical",
    13: "lightDown", 14: "lightUp", 15: "lightGrid", 16: "lightTrellis",
    17: "gray125", 18: "gray0625",
}


def _colour(index, default="FF000000"):
    # xlrd colour indexes are palette-based; only a few are predictable.
    if index is None or index >= 64:
        return default
    if index == 0:
        return "FF000000"
    if index == 1:
        return "FFFFFFFF"
    return default


def _convert_reconstruct(src: Path, dst: Path) -> bool:
    import xlrd
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, Border, PatternFill, Side
    from openpyxl.utils import get_column_letter

    book = xlrd.open_workbook(str(src), formatting_info=True)
    out = Workbook()
    out.remove(out.active)

    for sheet in book.sheets():
        ws = out.create_sheet(title=sheet.name)
        for rlo, rhi, clo, chi in sheet.merged_cells:
            ws.merge_cells(
                start_row=rlo + 1, start_column=clo + 1,
                end_row=rhi, end_column=chi,
            )
        for col_index in range(sheet.ncols):
            ws.column_dimensions[get_column_letter(col_index + 1)].width = sheet.computed_column_width(col_index)
        for row_index in range(sheet.nrows):
            info = sheet.rowinfo_map.get(row_index)
            if info is not None:
                ws.row_dimensions[row_index + 1].height = info.height
        for row_index in range(sheet.nrows):
            for col_index in range(sheet.ncols):
                cell = sheet.cell(row_index, col_index)
                value = _xlrd_cell_value(cell, book)
                out_cell = ws.cell(row=row_index + 1, column=col_index + 1, value=value)
                xf_index = sheet.cell_xf_index(row_index, col_index)
                xf = book.xf_list[xf_index]
                out_cell.number_format = book.format_map[xf.format_key].format_str
                font = book.font_list[xf.font_index]
                out_cell.font = Font(
                    name=font.name,
                    size=(font.height / 20.0) if font.height else None,
                    bold=bool(font.weight >= 700),
                    italic=bool(font.italic),
                )
                align = xf.alignment
                out_cell.alignment = Alignment(
                    horizontal=_HORIZ.get(align.hor_align),
                    vertical=_VERT.get(align.vert_align),
                    wrap_text=bool(align.text_wrapped),
                )
                border = xf.border
                side = lambda style: Side(style=_BORDER[style]) if _BORDER.get(style) else Side(style=None)
                out_cell.border = Border(
                    left=side(border.left_line_style),
                    right=side(border.right_line_style),
                    top=side(border.top_line_style),
                    bottom=side(border.bottom_line_style),
                )
                pattern = xf.background
                if pattern.fill_pattern:
                    fill_type = _FILL.get(pattern.fill_pattern)
                    if fill_type == "solid":
                        out_cell.fill = PatternFill(fill_type=fill_type, fgColor=_colour(pattern.pattern_colour_index), bgColor=_colour(pattern.background_colour_index))
    dst.parent.mkdir(parents=True, exist_ok=True)
    out.save(dst)
    return True


def _last_nonempty_rows_xls(path: Path):
    import xlrd
    book = xlrd.open_workbook(str(path))
    result = []
    for sheet in book.sheets():
        last = 0
        for row_index in reversed(range(sheet.nrows)):
            if any(sheet.cell(row_index, col_index).ctype not in (0, 6) for col_index in range(sheet.ncols)):
                last = row_index + 1
                break
        result.append((sheet.name, last))
    return result


def _last_nonempty_rows_xlsx(path: Path):
    from openpyxl import load_workbook
    book = load_workbook(path, read_only=True)
    result = []
    try:
        for sheet in book.worksheets:
            last = 0
            for index, row in enumerate(sheet.iter_rows(), 1):
                if any(cell.value is not None for cell in row):
                    last = index
            result.append((sheet.title, last))
    finally:
        book.close()
    return result


def _validate_conversion(src: Path, dst: Path):
    expected = _last_nonempty_rows_xls(src)
    actual = _last_nonempty_rows_xlsx(dst)
    if [name for name, _ in expected] != [name for name, _ in actual]:
        raise ValueError(
            "工作表集合不一致: "
            + ", ".join(name for name, _ in expected)
            + " vs "
            + ", ".join(name for name, _ in actual)
        )
    for (name, rows), (_, got) in zip(expected, actual):
        if rows != got:
            raise ValueError(f"工作表 {name} 有效行数不一致: xls {rows} vs xlsx {got}")


def convert_xls_to_xlsx(src, dst):
    src = Path(src)
    dst = Path(dst)
    if not _is_ole(src):
        raise ValueError(
            f"{src.name} 不是真正的 OLE .xls（常见为HTML/XML伪xls），请另存为xls或xlsx后重试"
        )
    attempts = []
    for converter, name, fidelity in (
        (_convert_libreoffice, "libreoffice", "high"),
        (_convert_excel_com, "excel_com", "high"),
        (_convert_reconstruct, "reconstruct", "basic"),
    ):
        if dst.exists():
            dst.unlink()
        try:
            ok = converter(src, dst)
            if ok and dst.exists():
                _validate_conversion(src, dst)
                return {
                    "original_format": "xls",
                    "converter": name,
                    "fidelity": fidelity,
                    "formula_values_unverified": converter is _convert_reconstruct,
                    "original_sha256": sha256_file(src),
                    "canonical_sha256": sha256_file(dst),
                }
            attempts.append(f"{name}: no output")
        except Exception as exc:
            attempts.append(f"{name}: {exc}")
            if dst.exists():
                try:
                    dst.unlink()
                except Exception:
                    pass
    raise ValueError(f"{src.name} 转换失败（{'；'.join(attempts)}）")


def normalize_directory(root, out_root):
    root = Path(root).resolve()
    out = Path(out_root)
    out.mkdir(parents=True, exist_ok=True)
    manifest = {"version": 1, "sources": [], "unsupported": []}
    targets = {}

    def copy_xlsx(path, rel):
        canonical = rel
        dst = out / canonical
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dst)
        return {
            "original_file": rel,
            "original_format": "xlsx",
            "canonical_file": canonical,
            "converter": None,
            "fidelity": "exact",
            "formula_values_unverified": False,
            "original_sha256": sha256_file(path),
            "canonical_sha256": sha256_file(dst),
        }

    # Assign plain canonical names to xlsx first so a same-stem .xls becomes a
    # deterministic `.legacy.xlsx` shard instead of overwriting the xlsx.
    xlsx_paths = [p for p in list_excel_files(root) if p.suffix.lower() == ".xlsx"]
    xls_paths = [p for p in list_excel_files(root) if p.suffix.lower() == ".xls"]
    for path in xlsx_paths:
        rel = path.relative_to(root).as_posix()
        entry = copy_xlsx(path, rel)
        targets[entry["canonical_file"]] = rel
        manifest["sources"].append(entry)
    for path in xls_paths:
        rel = path.relative_to(root).as_posix()
        base = rel[:-4]
        canonical = base + ".xlsx"
        if canonical in targets:
            canonical = base + ".legacy.xlsx"
            suffix = 2
            while canonical in targets:
                canonical = f"{base}.legacy{suffix}.xlsx"
                suffix += 1
        dst = out / canonical
        entry = convert_xls_to_xlsx(path, dst)
        entry["original_file"] = rel
        entry["canonical_file"] = canonical
        targets[canonical] = rel
        manifest["sources"].append(entry)
    for path in unsupported_excel_files(root):
        manifest["unsupported"].append(
            {"file": path.relative_to(root).as_posix(), "reason": "unsupported_excel_format"}
        )
    return manifest
