"""Read any INSTAT spreadsheet into plain grids.

Every reader returns a list of (sheet_name, grid), where grid is a list of rows
and each cell is None, a str, or a float. Merged ranges are filled with their
top-left value so multi-level headers can be read column by column.
"""
import csv
import os
import xml.etree.ElementTree as ET

MAX_ROWS = 6000
MAX_COLS = 400
SS = "{urn:schemas-microsoft-com:office:spreadsheet}"


def _clean(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    return s or None


def _trim(grid):
    """Drop trailing empty rows/columns and pad rows to the same width."""
    grid = [row[:MAX_COLS] for row in grid[:MAX_ROWS]]
    while grid and not any(c is not None for c in grid[-1]):
        grid.pop()
    width = 0
    for row in grid:
        for j in range(len(row) - 1, -1, -1):
            if row[j] is not None:
                width = max(width, j + 1)
                break
    return [list(row[:width]) + [None] * (width - len(row[:width])) for row in grid]


def _fill_merged(grid, ranges):
    """ranges: iterable of (r0, r1, c0, c1) inclusive, 0-based."""
    for r0, r1, c0, c1 in ranges:
        if r0 >= len(grid):
            continue
        v = grid[r0][c0] if c0 < len(grid[r0]) else None
        if v is None:
            continue
        for r in range(r0, min(r1, len(grid) - 1) + 1):
            for c in range(c0, min(c1, len(grid[r]) - 1) + 1):
                if grid[r][c] is None:
                    grid[r][c] = v


def read_xlsx(path):
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True)
    out = []
    for ws in wb.worksheets:
        # Walk only the stored cells: some sheets declare a used range of
        # millions of empty cells because of formatting.
        cells = {(r - 1, c - 1): _clean(cell.value) for (r, c), cell in ws._cells.items()
                 if r <= MAX_ROWS and c <= MAX_COLS and cell.value is not None}
        if not cells:
            out.append((ws.title, []))
            continue
        nrows = max(k[0] for k in cells) + 1
        ncols = max(k[1] for k in cells) + 1
        grid = [[None] * ncols for _ in range(nrows)]
        for (r, c), v in cells.items():
            grid[r][c] = v
        grid = _trim(grid)
        _fill_merged(grid, [(m.min_row - 1, m.max_row - 1, m.min_col - 1, m.max_col - 1)
                            for m in ws.merged_cells.ranges])
        out.append((ws.title, grid))
    return out


def read_xls_binary(path):
    import xlrd
    try:
        wb = xlrd.open_workbook(path, formatting_info=True)
    except Exception:  # noqa: BLE001 - some files reject formatting_info
        wb = xlrd.open_workbook(path)
    out = []
    for sh in wb.sheets():
        grid = []
        for r in range(min(sh.nrows, MAX_ROWS)):
            row = []
            for c in range(min(sh.ncols, MAX_COLS)):
                cell = sh.cell(r, c)
                row.append(None if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK,
                                                  xlrd.XL_CELL_ERROR) else _clean(cell.value))
            grid.append(row)
        grid = _trim(grid)
        _fill_merged(grid, [(r0, r1 - 1, c0, c1 - 1) for r0, r1, c0, c1 in getattr(sh, "merged_cells", [])])
        out.append((sh.name, grid))
    return out


def read_xml_spreadsheet(path):
    """Excel 2003 XML ("SpreadsheetML"), which INSTAT serves with a .xls name."""
    root = ET.parse(path).getroot()
    out = []
    for ws in root.iter(SS + "Worksheet"):
        name = ws.get(SS + "Name") or "Sheet"
        table = ws.find(SS + "Table")
        if table is None:
            continue
        cells, merges = {}, []
        r = -1
        for row in table.iter(SS + "Row"):
            r = int(row.get(SS + "Index")) - 1 if row.get(SS + "Index") else r + 1
            if r >= MAX_ROWS:
                break
            c = -1
            for cell in row.iter(SS + "Cell"):
                c = int(cell.get(SS + "Index")) - 1 if cell.get(SS + "Index") else c + 1
                data = cell.find(SS + "Data")
                if data is not None:
                    text = "".join(data.itertext())
                    if data.get(SS + "Type") == "Number":
                        try:
                            cells[(r, c)] = float(text)
                        except ValueError:
                            cells[(r, c)] = _clean(text)
                    else:
                        cells[(r, c)] = _clean(text)
                across = int(cell.get(SS + "MergeAcross") or 0)
                down = int(cell.get(SS + "MergeDown") or 0)
                if across or down:
                    merges.append((r, r + down, c, c + across))
                c += across
        if not cells:
            continue
        nrows = max(k[0] for k in cells) + 1
        ncols = min(max(k[1] for k in cells) + 1, MAX_COLS)
        grid = [[cells.get((i, j)) for j in range(ncols)] for i in range(nrows)]
        _fill_merged(grid, merges)
        out.append((name, _trim(grid)))
    return out


def read_csv(path):
    with open(path, newline="", encoding="utf-8-sig", errors="replace") as f:
        sample = f.read(4096)
        f.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        grid = [[_clean(v) for v in row] for row in csv.reader(f, dialect)]
    return [("csv", _trim(grid))]


def read_any(path):
    ext = os.path.splitext(path)[1].lower()
    with open(path, "rb") as f:
        head = f.read(512)
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        return read_xls_binary(path)
    if head.startswith(b"PK"):
        if ext == ".xlsb":
            raise ValueError("xlsb is not supported")
        return read_xlsx(path)
    if b"urn:schemas-microsoft-com:office:spreadsheet" in head or (
            head.lstrip().startswith(b"<?xml") and ext in (".xls", ".xml")):
        return read_xml_spreadsheet(path)
    if ext == ".csv":
        return read_csv(path)
    raise ValueError(f"unknown format: {path}")
