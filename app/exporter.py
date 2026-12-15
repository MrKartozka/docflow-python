from __future__ import annotations

import io
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from app.db import Document
from app.parser import kopeks_to_rub_str

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_excel_cell(value: str) -> str:
    """Защита от Excel Formula Injection (CSV/XLSX injection)."""
    if value and value[0] in _FORMULA_PREFIXES:
        return f"'{value}"
    return value


def build_document_xlsx(doc: Document) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Сверка документа"

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="0F2B33", end_color="0F2B33", fill_type="solid")

    ws.append(["Поставщик", sanitize_excel_cell(doc.supplier)])
    ws.append(["Номер документа", sanitize_excel_cell(doc.invoice_number)])
    ws.append(["Статус сверки", "Совпадает" if doc.status == "ok" else "Расхождение!"])
    ws.append(["Сумма по строкам (₽)", kopeks_to_rub_str(doc.calculated_total_kopeks)])
    ws.append([
        "Итого в документе (₽)",
        kopeks_to_rub_str(doc.declared_total_kopeks) if doc.declared_total_kopeks is not None else "Не указано",
    ])
    ws.append(["Расхождение (₽)", kopeks_to_rub_str(doc.diff_kopeks)])
    ws.append([])

    headers = ["№", "Наименование", "Кол-во", "Цена (₽)", "Сумма (₽)"]
    ws.append(headers)
    header_row = ws.max_row
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=header_row, column=col_idx)
        cell.font = header_font
        cell.fill = header_fill

    for idx, item in enumerate(doc.items, start=1):
        ws.append([
            idx,
            sanitize_excel_cell(item.name),
            item.quantity,
            kopeks_to_rub_str(item.unit_price_kopeks),
            kopeks_to_rub_str(item.line_total_kopeks),
        ])

    for col in ("A", "B", "C", "D", "E"):
        ws.column_dimensions[col].width = 40 if col == "B" else 18

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
