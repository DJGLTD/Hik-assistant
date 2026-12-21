"""Read and update the recorder's exported XLS plate list."""

from io import BytesIO
import math

XLS_MAGIC = bytes.fromhex("d0cf11e0a1b11ae1")


def read_plate_list(data):
    """Validate the recorder template and return its rows for comparison."""
    import xlrd

    if not data.startswith(XLS_MAGIC) or len(data) > 32 * 1024 * 1024:
        raise ValueError("Unsupported plate list")
    book = xlrd.open_workbook(file_contents=data, formatting_info=True)
    if book.nsheets != 1:
        raise ValueError("Unsupported plate list sheets")
    sheet = book.sheet_by_index(0)
    if sheet.ncols != 3 or sheet.nrows > 30002:
        raise ValueError("Unsupported plate list layout")
    header = next((i for i in range(min(10, sheet.nrows))
                   if [str(v).strip().casefold() for v in sheet.row_values(i)][:2] == ["no", "plate num"]
                   and str(sheet.cell_value(i, 2)).strip().casefold() == "group(0 blocklist, 1 allowlist)"), None)
    if header is None:
        raise ValueError("Unrecognized plate list headings")
    rows = tuple(tuple(sheet.row_values(i)) for i in range(sheet.nrows))
    return book, sheet, header, rows


def update_plate_list(data, plate, group):
    """Update one entry while retaining the other rows and workbook formatting."""
    from xlutils.copy import copy

    if group not in (0, 1) or not plate or len(plate) > 32:
        raise ValueError("Invalid plate or group")
    book, sheet, header, rows = read_plate_list(data)
    matches = [i for i in range(header + 1, sheet.nrows)
               if str(sheet.cell_value(i, 1)).strip().casefold() == plate.casefold()]
    if len(matches) > 1:
        raise ValueError("Duplicate plate entries")
    output = copy(book)
    target = output.get_sheet(0)
    if matches:
        target.write(matches[0], 2, group)
    else:
        numbers = [int(v[0]) for v in rows[header + 1:]
                   if isinstance(v[0], (int, float)) and math.isfinite(v[0])]
        row = sheet.nrows
        if row >= 30002:
            raise ValueError("Plate list is full")
        target.write(row, 0, max(numbers, default=0) + 1)
        target.write(row, 1, plate)
        target.write(row, 2, group)
    buffer = BytesIO()
    output.save(buffer)
    return buffer.getvalue(), rows


def plate_entries(data):
    """Return normalized plate groups for post-import verification."""
    _, sheet, header, _ = read_plate_list(data)
    entries = {}
    for i in range(header + 1, sheet.nrows):
        plate = str(sheet.cell_value(i, 1)).strip().casefold()
        if not plate:
            continue
        group = str(sheet.cell_value(i, 2)).strip()
        if group in ("0", "0.0"):
            group = 0
        elif group in ("1", "1.0"):
            group = 1
        else:
            raise ValueError("Unrecognized plate group")
        if plate in entries:
            raise ValueError("Duplicate plate entries")
        entries[plate] = group
    return entries
