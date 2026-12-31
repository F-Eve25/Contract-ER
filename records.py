"""Read flat HR tables and update a copy of the candidate workbook."""
import csv
import io
from datetime import date, datetime
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

STATUS = ['generation_status','generated_at','error_reason','file_name','template_used']


def clean(value):
    if isinstance(value, date):
        return value.strftime('%d %B %Y')
    return '' if value is None else str(value).strip().replace('\r\n','\n')


def literal(cell, value):
    cell.value = value
    cell.data_type = 's'


def read_table(file, candidate=False):
    if file.filename.lower().endswith('.xlsx'):
        book = load_workbook(io.BytesIO(file.read()), keep_links=False)
    elif file.filename.lower().endswith('.csv'):
        book = Workbook()
        for i, row in enumerate(csv.reader(io.StringIO(file.read().decode('utf-8-sig'))),1):
            for j, value in enumerate(row,1):
                literal(book.active.cell(i,j),value)
        for col in book.active.columns:
            book.active.column_dimensions[col[0].column_letter].width = min(55,max(len(c.value or '') for c in col)+5)
    else:
        raise ValueError('Use an XLSX or UTF-8 CSV file.')
    sheet = book.worksheets[0]
    if sheet.max_column > 256 or sheet.max_row > 10001:
        raise ValueError('Use a flat list with up to 10,000 rows and 256 columns.')
    headers = [clean(c.value) for c in sheet[1]]
    while headers and not headers[-1]:
        headers.pop()
    if '' in headers or len(headers)!=len(set(headers)):
        raise ValueError('Each column needs a unique header in row 1.')
    key = 'intern_id' if candidate else 'job_id'
    required = {'job_id','intern_id','intern_full_name'} if candidate else {'job_id'}
    if required-set(headers):
        raise ValueError(f"Missing from {'candidate' if candidate else 'job'} file: "+', '.join(sorted(required-set(headers))))
    rows, seen = {}, set()
    for i, cells in enumerate(sheet.iter_rows(min_row=2),2):
        if any(c.data_type in ('f','e') for c in cells):
            raise ValueError(f'Row {i} contains a formula or spreadsheet error. Paste values first.')
        if any(clean(c.value) for c in cells[len(headers):]):
            raise ValueError(f'Row {i} has data without a column header.')
        row = dict(zip(headers,[clean(c.value) for c in cells]))
        if not any(row.values()):
            continue
        if row[key] in seen and row[key]:
            raise ValueError(f'Duplicate {key} in row {i}. Check both entries.')
        if not candidate and not row[key]:
            raise ValueError(f'Missing job_id in job list row {i}.')
        seen.add(row[key])
        rows[i] = row
    if not rows:
        raise ValueError('A file has no data rows.')
    return book, rows


def status_copy(book, report, template):
    sheet = book.worksheets[0]
    headers = [clean(c.value) for c in sheet[1]]
    now = datetime.now().astimezone().isoformat(timespec='seconds')
    for field,width in zip(STATUS,[24,32,52,44,38]):
        if field not in headers:
            headers.append(field)
        j = headers.index(field)+1
        head = sheet.cell(1,j,field)
        head.font = Font(name='Helvetica Neue',bold=True,color='FFFFFF',size=10)
        head.fill = PatternFill('solid',fgColor='233B50')
        sheet.column_dimensions[get_column_letter(j)].width = width
        for item in report:
            if item['status']=='Skipped':
                continue
            values = [item['status'],now if item['filename'] else '',item['problem'],item['filename'],template]
            cell = sheet.cell(item['row'],j)
            literal(cell,values[STATUS.index(field)])
            if field=='generation_status':
                cell.fill = PatternFill('solid',fgColor='DBF4E9' if item['filename'] else 'FFE5DB')
    sheet.auto_filter.ref = sheet.dimensions
    sheet.freeze_panes = 'D2'
    buf = io.BytesIO()
    book.save(buf)
    return buf.getvalue()
