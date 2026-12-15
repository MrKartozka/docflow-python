from __future__ import annotations

import io
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

from openpyxl import load_workbook
from pypdf import PdfReader

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
ALLOWED_EXTENSIONS = {".txt", ".csv", ".pdf", ".xlsx"}


def extract_text_from_file(filename: str, content: bytes) -> str:
    if not content:
        raise ValueError("Файл пуст")
    if len(content) > MAX_UPLOAD_BYTES:
        raise ValueError("Файл больше 5 МБ")

    ext = Path(filename or "").suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValueError("Поддерживаются только файлы .pdf, .xlsx, .csv и .txt")

    if ext in {".txt", ".csv"}:
        for encoding in ("utf-8-sig", "utf-8", "cp1251"):
            try:
                return content.decode(encoding)
            except UnicodeDecodeError:
                continue
        raise ValueError("Не удалось прочитать кодировку текстового файла")

    if ext == ".pdf":
        reader = PdfReader(io.BytesIO(content))
        pages = [page.extract_text() or "" for page in reader.pages]
        text = "\n".join(pages).strip()
        if not text:
            raise ValueError("В PDF не найден текстовый слой (возможно, это скан-картинка)")
        return text

    wb = load_workbook(io.BytesIO(content), data_only=True, read_only=True)
    lines: list[str] = []
    for ws in wb.worksheets:
        for row in ws.iter_rows(values_only=True):
            cells = [str(c).strip() for c in row if c is not None and str(c).strip()]
            if not cells:
                continue
            lines.append(" | ".join(cells) if len(cells) >= 3 else " ".join(cells))
    wb.close()
    return "\n".join(lines)


@dataclass(frozen=True)
class ParsedItem:
    name: str
    quantity: int
    unit_price_kopeks: int
    line_total_kopeks: int


@dataclass(frozen=True)
class ParsedDocument:
    supplier: str
    invoice_number: str
    declared_total_kopeks: int | None
    calculated_total_kopeks: int
    diff_kopeks: int
    status: str
    parser_mode: str
    items: list[ParsedItem]


def rub_to_kopeks(raw: str) -> int:
    """Строгое преобразование суммы в рублях в целые копейки без float."""
    cleaned = raw.replace("\u00a0", "").replace(" ", "").replace("₽", "").replace("руб.", "").replace("руб", "").strip()
    cleaned = cleaned.replace(",", ".")
    try:
        val = Decimal(cleaned)
    except InvalidOperation as exc:
        raise ValueError(f"Некорректная сумма: {raw!r}") from exc
    return int((val * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def kopeks_to_rub_str(kopeks: int) -> str:
    sign = "-" if kopeks < 0 else ""
    abs_k = abs(kopeks)
    return f"{sign}{abs_k // 100}.{abs_k % 100:02d}"


_SUPPLIER_RE = re.compile(r"(?:поставщик|контрагент|от)\s*[:\-]\s*(.+)", re.IGNORECASE)
_INVOICE_RE = re.compile(r"(?:сч[её]т|накладная|акт)\s*(?:№|#)?\s*([A-Za-zА-Яа-я0-9\-/]+)", re.IGNORECASE)
_TOTAL_RE = re.compile(r"(?:итого|всего\s+к\s+оплате|к\s+оплате)\s*[:\-]?\s*([0-9\s\u00a0]+(?:[.,][0-9]{1,2})?)", re.IGNORECASE)

# Форматы строк:
# 1) "Товар | 2 | 1500.50 | 3001.00" или "Товар; 2; 1500,50"
# 2) "1. Товар - 2 шт x 1500.50"
_DELIM_ITEM_RE = re.compile(
    r"^(?:\d+[.)]\s*)?(?P<name>[^|;\t]+?)\s*[|;\t]\s*(?P<qty>\d+)\s*(?:шт\.?|усл\.?|ед\.?)?\s*[|;\t]\s*(?P<price>[0-9\s\u00a0]+(?:[.,][0-9]{1,2})?)(?:\s*[|;\t]\s*(?P<total>[0-9\s\u00a0]+(?:[.,][0-9]{1,2})?))?$",
    re.IGNORECASE,
)
_INLINE_ITEM_RE = re.compile(
    r"^(?:\d+[.)]\s*)?(?P<name>.+?)\s*[-—]\s*(?P<qty>\d+)\s*(?:шт\.?|усл\.?|ед\.?)?\s*[xх*×]\s*(?P<price>[0-9\s\u00a0]+(?:[.,][0-9]{1,2})?)",
    re.IGNORECASE,
)


def parse_document_text(text: str) -> ParsedDocument:
    """Детерминированный разбор текста счёта/прайса с проверкой итогов до 1 копейки."""
    if not text or not text.strip():
        raise ValueError("Текст документа пуст")

    supplier = "Не указан"
    invoice_number = "Без номера"
    declared_total_kopeks: int | None = None
    items: list[ParsedItem] = []

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        if supplier == "Не указан":
            m_sup = _SUPPLIER_RE.search(line)
            if m_sup:
                supplier = m_sup.group(1).strip()
                continue

        if invoice_number == "Без номера":
            m_inv = _INVOICE_RE.search(line)
            if m_inv and not _DELIM_ITEM_RE.match(line):
                invoice_number = m_inv.group(1).strip()
                continue

        m_tot = _TOTAL_RE.search(line)
        if m_tot:
            declared_total_kopeks = rub_to_kopeks(m_tot.group(1))
            continue

        m_item = _DELIM_ITEM_RE.match(line) or _INLINE_ITEM_RE.match(line)
        if m_item:
            name = m_item.group("name").strip()
            qty = int(m_item.group("qty"))
            unit_price = rub_to_kopeks(m_item.group("price"))
            line_total = qty * unit_price
            items.append(
                ParsedItem(
                    name=name,
                    quantity=qty,
                    unit_price_kopeks=unit_price,
                    line_total_kopeks=line_total,
                )
            )

    if not items:
        raise ValueError("Не удалось найти позиции товаров/услуг. Формат строки: 'Название | кол-во | цена'")

    calculated_total_kopeks = sum(item.line_total_kopeks for item in items)
    if declared_total_kopeks is None:
        diff_kopeks = 0
        status = "ok"
    else:
        diff_kopeks = calculated_total_kopeks - declared_total_kopeks
        status = "ok" if diff_kopeks == 0 else "mismatch"

    return ParsedDocument(
        supplier=supplier,
        invoice_number=invoice_number,
        declared_total_kopeks=declared_total_kopeks,
        calculated_total_kopeks=calculated_total_kopeks,
        diff_kopeks=diff_kopeks,
        status=status,
        parser_mode="deterministic",
        items=items,
    )
