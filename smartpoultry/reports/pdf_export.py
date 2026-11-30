"""Printable PDF for the same saved scope as the Excel workbook."""
from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle

from .excel_export import _period_totals, report_records


def build_report_pdf(report):
    records = report_records(report)
    totals = _period_totals(records)
    total_chickens = sum(flock.quantity for flock in records['flocks'] if flock.status == 'active')
    styles = getSampleStyleSheet()
    styles['BodyText'].fontSize = 9
    styles['BodyText'].leading = 11
    styles.add(ParagraphStyle('ReportTitle', parent=styles['Heading1'], alignment=styles['Title'].alignment))
    content = []

    def paragraph(value, style='BodyText'):
        return Paragraph(escape(str(value) if value is not None else ''), styles[style])

    def section(title, headers, rows):
        content.append(paragraph(title, 'Heading2'))
        data = [[paragraph(header) for header in headers]]
        data += [[paragraph(value) for value in row] for row in rows]
        if len(data) == 1:
            content.append(paragraph('No records in this section.'))
            return
        table = LongTable(data, colWidths=[710 / len(headers)] * len(headers), repeatRows=1, splitInRow=1)
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#d9efe5')),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LINEBELOW', (0, 0), (-1, -1), 0.25, colors.HexColor('#d1d5db')),
        ]))
        content.extend([table, Spacer(1, 8)])

    content.extend([
        paragraph('SmartPoultry', 'Title'),
        paragraph(report.title, 'ReportTitle'),
        paragraph(f'Poultry Farm Owner: {report.user.username}'),
        paragraph(f'{report.branch_label or "All branches"} | {report.start_date:%d %b %Y} to {report.end_date:%d %b %Y}'),
    ])
    section('Summary', ('Revenue (PHP)', 'Expenses (PHP)', 'Profit (PHP)', 'Eggs', 'Deaths', 'Active chickens now'),
            [(*(f'{totals[key]:,.2f}' for key in ('revenue', 'expenses', 'profit')),
              totals['eggs'], totals['mortality'], total_chickens)])
    section('Revenue', ('Date', 'Branch', 'Product', 'Quantity', 'Amount (PHP)'),
            [(row.date, row.branch or '', row.get_revenue_type_display(), row.quantity, row.total_amount)
             for row in records['revenue']])
    section('Expenses', ('Date', 'Branch', 'Type', 'Description', 'Amount (PHP)'),
            [(row.date, row.branch or '', row.get_expense_type_display(), row.description, row.amount)
             for row in records['expenses']])
    section('Production', ('Date', 'Branch', 'Flock', 'Product', 'Quantity', 'Unit'),
            [(row.date, row.branch or '', row.flock.flock_id, row.get_product_type_display(), row.quantity, row.unit)
             for row in records['production']])
    section('Mortality', ('Date', 'Branch', 'Flock', 'Quantity', 'Reason'),
            [(row.date, row.branch or '', row.flock.flock_id, row.quantity, row.get_reason_display())
             for row in records['mortality']])
    section('Flocks', ('Branch', 'Flock', 'Breed', 'Quantity', 'Status'),
            [(row.branch or '', row.flock_id, row.get_breed_display(), row.quantity, row.get_status_display())
             for row in records['flocks']])
    if report.branch_filter and report.branch_filter != 'unassigned':
        section('Inventory', ('Item', 'Distributed', 'Received', 'Used', 'Remaining now', 'Unit'),
                [(lot.inventory.name, lot.date, lot.quantity, lot.used or 0, lot.quantity - (lot.used or 0), lot.unit_snapshot)
                 for lot in records['inventory']])
    else:
        section('Inventory', ('Item', 'Type', 'Quantity', 'Unit'),
                [(item.name, item.get_item_type_display(), item.quantity, item.unit) for item in records['inventory']])
    stream = BytesIO()
    SimpleDocTemplate(stream, pagesize=landscape(letter), leftMargin=32, rightMargin=32, title='SmartPoultry Report').build(content)
    return stream.getvalue()
