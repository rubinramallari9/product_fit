"""Turn a formatted INSTAT table (grid) into long-format observations.

Each observation is one numeric cell with the labels that describe it:
    row_label  - the label column(s) on the left, joined with " | "
    col_label  - the header row(s) above, joined with " | "
    value      - float

The layout rules come from how INSTAT builds its tables: title lines on top,
one to three header rows (often with years), label column(s) on the left,
optional section rows ("Meshkuj", "Femra") inside the data, and footnotes
("Burimi: ...") at the bottom.
"""
import re
from collections import Counter

MISSING = {"..", "...", "c", "-", "–", ":", "x", "n/a", "na", "*", "z"}
NUM_RE = re.compile(r"^[-+]?\d{1,3}(?:[  ]\d{3})+(?:[.,]\d+)?$|^[-+]?\d+(?:[.,]\d+)?$")
YEAR_RE = re.compile(r"(?<!\d)(19[5-9]\d|20[0-4]\d)(?!\d)")
QUARTER_RE = re.compile(r"\b(?:T|Tr\.?|Q)\s*([1-4])\b", re.I)
MONTHS = {
    "janar": 1, "shkurt": 2, "mars": 3, "prill": 4, "maj": 5, "qershor": 6, "korrik": 7,
    "gusht": 8, "shtator": 9, "tetor": 10, "nentor": 11, "nëntor": 11, "dhjetor": 12,
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7,
    "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
}
FOOTNOTE_RE = re.compile(r"^(burimi|source|shënim|shenim|note|\*|\(\*|\d\)|fusnot)", re.I)


def as_number(v):
    """Return float for numeric cells, 'MISSING' for suppressed values, else None."""
    if isinstance(v, float):
        return v
    if isinstance(v, str):
        s = v.strip()
        if s.lower() in MISSING:
            return "MISSING"
        if NUM_RE.match(s):
            s = s.replace(" ", "").replace(" ", "")
            if s.count(",") == 1 and "." not in s:
                s = s.replace(",", ".")
            try:
                return float(s)
            except ValueError:
                return None
    return None


def is_year(v):
    return isinstance(v, float) and v.is_integer() and 1950 <= v <= 2049


def text(v):
    if v is None:
        return ""
    if isinstance(v, float):
        return str(int(v)) if v.is_integer() else str(v)
    return re.sub(r"\s+", " ", v).strip()


def find_period(label):
    """Best-effort period from a label: '2025', '2025-Q3', '2025-10'."""
    if not label:
        return None
    years = YEAR_RE.findall(label)
    if not years:
        return None
    year = years[-1]
    q = QUARTER_RE.search(label)
    if q:
        return f"{year}-Q{q.group(1)}"
    low = label.lower()
    ytd = re.search(r"\b(janar|january)\s*-\s*(\w+)", low)
    if ytd and MONTHS.get(ytd.group(2), 1) != 1:  # "Janar - Qershor 2025": January to June
        return f"{year}-YTD{MONTHS[ytd.group(2)]:02d}"
    for name, m in MONTHS.items():
        if re.search(r"\b" + name + r"\b", low):
            return f"{year}-{m:02d}"
    return year


def _numeric_cells(row, start=0):
    return [(j, as_number(v)) for j, v in enumerate(row) if j >= start and as_number(v) is not None]


def _is_header_numeric(row, k):
    """A row whose only numbers are years: a header like '| 2019 | 2020 | 2021'."""
    nums = [(j, n) for j, n in _numeric_cells(row, k) if n != "MISSING"]
    return bool(nums) and all(is_year(n) for _, n in nums)


def _is_text_header(row, k):
    vals = [v for v in row[k:] if v is not None]
    return len(vals) >= 2 and all(as_number(v) is None for v in vals)


def _col_labels(header_rows, k, width):
    rows = [list(r) + [None] * (width - len(r)) for r in header_rows]
    # horizontal forward fill for all but the last header row (spanning headers)
    for r in rows[:-1]:
        last = None
        for j in range(k, width):
            if r[j] is not None:
                last = r[j]
            elif last is not None:
                r[j] = last
    labels = []
    for j in range(width):
        parts = []
        for r in rows:
            t = text(r[j]) if j >= k else ""
            if t and (not parts or parts[-1] != t):
                parts.append(t)
        labels.append(" | ".join(parts))
    return labels


def tidy_grid(grid):
    """Return (meta, observations). observations: list of dicts."""
    if not grid:
        return {}, []
    width = max(len(r) for r in grid)
    grid = [list(r) + [None] * (width - len(r)) for r in grid]

    # candidate data rows: >= 2 numbers (or 1 for 2-column tables), not a year-only header
    min_nums = 1 if width <= 2 else 2
    numeric_rows = [i for i, r in enumerate(grid)
                    if len(_numeric_cells(r, 1 if width > 1 else 0)) >= min_nums]
    if not numeric_rows:
        return {}, []

    # number of label columns = most common position of the first number in data rows
    firsts = Counter()
    for i in numeric_rows:
        if not _is_header_numeric(grid[i], 1):
            nums = _numeric_cells(grid[i], 1)
            if nums:
                firsts[nums[0][0]] += 1
    k = firsts.most_common(1)[0][0] if firsts else 1
    k = max(1, k)

    first_data = next((i for i in numeric_rows if not _is_header_numeric(grid[i], k)), None)
    if first_data is None:
        return {}, []

    # title block: leading rows with text only in the first columns
    title_lines = []
    header_rows = []
    first_section = None  # a label-only row between the header and the first data row
    for i in range(first_data):
        r = grid[i]
        right = [v for v in r[k:] if v is not None]
        left = [text(v) for v in r[:k] if v is not None]
        distinct = {text(v) for v in r if v is not None}
        merged_title = len(distinct) == 1 and bool(right) and as_number(right[0]) is None
        if (not right and left or merged_title) and not header_rows:
            if merged_title and not left:
                left = list(distinct)
            title_lines.append(" ".join(left))
        elif not right and left and header_rows:
            # a section label, unless it repeats the label columns' own headings ("KODI | Përshkrimi")
            headings = {text(v) for h in header_rows for v in h[:k] if v is not None}
            lab = " ".join(left)
            if not set(left) & headings and not FOOTNOTE_RE.match(lab) and len(lab) < 120:
                first_section = (lab, i)
        elif right or left:
            header_rows.append(r)
    col_labels = _col_labels(header_rows, k, width) if header_rows else [""] * width
    # label columns' own header text (e.g. "Qarku/Prefecture") for context
    label_header = " | ".join(dict.fromkeys(t for t in (text(v) for r in header_rows for v in r[:k]) if t))

    meta = {"title": " / ".join(title_lines[:3]), "label_columns": k,
            "label_header": label_header, "header_rows": len(header_rows)}

    # Stacked tables ("Gjendje në fund të vitit 2021" ... next block "... 2022"):
    # the caption above each block carries the year. The first caption sits in
    # the title lines, so it is only applied once a second block shows up.
    caption = title_lines[-1] if len(title_lines) > 1 and YEAR_RE.search(title_lines[-1]) else None
    stacked = False

    obs = []
    section, section_row = first_section or ("", None)
    sections_in_data = False
    carry = [None] * k
    i = first_data
    while i < len(grid):
        r = grid[i]
        nums = [(j, n) for j, n in _numeric_cells(r, k)]
        labels_raw = [text(v) for v in r[:k]]

        # a new header block inside the sheet (tables stacked vertically)
        if _is_header_numeric(r, k) or (_is_text_header(r, k) and not nums):
            block = [r]
            j = i + 1
            while j < len(grid) and (_is_header_numeric(grid[j], k) or _is_text_header(grid[j], k)
                                     or not any(v is not None for v in grid[j])):
                if any(v is not None for v in grid[j]):
                    block.append(grid[j])
                j += 1
            if j < len(grid) and _numeric_cells(grid[j], k):
                col_labels = _col_labels(block, k, width)
                keep = section_row is not None and i - section_row <= 3
                if keep and not stacked and caption:
                    for o in obs:
                        o["row_label"] = f"{caption} | {o['row_label']}"
                        o["period"] = o["period"] or find_period(caption)
                stacked = stacked or keep
                section = section if keep else ""
                carry = [None] * k
                i = j
                continue

        if not nums:
            lab = " ".join(t for t in labels_raw if t)
            if lab and not FOOTNOTE_RE.match(lab) and len(lab) < 120:
                section = lab
                section_row = i
                carry = [None] * k
                sections_in_data = True
            i += 1
            continue

        # forward-fill label columns except the last one (hierarchical labels)
        for c in range(k):
            if labels_raw[c]:
                carry[c] = labels_raw[c]
                for d in range(c + 1, k):
                    carry[d] = None
            elif c < k - 1 and carry[c]:
                labels_raw[c] = carry[c]
        parts = [t for t in labels_raw if t]
        if section and (not parts or parts[0] != section):
            parts = [section] + parts
        row_label = " | ".join(parts)

        for j, n in nums:
            if n == "MISSING":
                continue
            cl = col_labels[j] if j < len(col_labels) else ""
            obs.append({"row": i + 1, "col": j + 1, "row_label": row_label, "col_label": cl,
                        "value": n, "period": find_period(cl) or find_period(row_label)})
        i += 1
    # A label-only row right above the data is a section ("Meshkuj" ... "Femra") only when the
    # table has more sections below it; otherwise it is the label column's heading ("Emërtimi").
    if first_section and not sections_in_data:
        prefix = first_section[0] + " | "
        for o in obs:
            if o["row_label"].startswith(prefix):
                o["row_label"] = o["row_label"][len(prefix):]
    return meta, obs
