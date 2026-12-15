from __future__ import annotations

import io
import os
import tempfile

from fastapi.testclient import TestClient
from openpyxl import load_workbook

# Изолированная временная БД для тестов
_tmp_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_tmp_db.close()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp_db.name}"

from app.db import init_db  # noqa: E402
from app.exporter import sanitize_excel_cell  # noqa: E402
from app.main import app  # noqa: E402
from app.parser import kopeks_to_rub_str, parse_document_text, rub_to_kopeks  # noqa: E402

init_db()
client = TestClient(app)


def test_kopeks_conversion_exact_without_float_drift():
    assert rub_to_kopeks("1 250,50 ₽") == 125050
    assert rub_to_kopeks("0.01") == 1
    assert kopeks_to_rub_str(125050) == "1250.50"
    assert kopeks_to_rub_str(-1) == "-0.01"


def test_parser_matches_exact_invoice_total():
    text = """
    Поставщик: ООО Альфа
    Счёт № 105
    1. Услуга доставки | 2 | 1500.25
    2. Упаковка | 3 | 100.00
    Итого: 3300.50
    """
    parsed = parse_document_text(text)
    assert parsed.supplier == "ООО Альфа"
    assert parsed.invoice_number == "105"
    assert parsed.status == "ok"
    assert parsed.diff_kopeks == 0
    assert len(parsed.items) == 2


def test_parser_catches_one_kopeck_mismatch():
    text = """
    Поставщик: ИП Смирнов
    Накладная № 77
    Короб 600x400 | 100 | 64.33
    Итого: 6432.99
    """
    parsed = parse_document_text(text)
    assert parsed.status == "mismatch"
    assert parsed.calculated_total_kopeks == 643300
    assert parsed.declared_total_kopeks == 643299
    assert parsed.diff_kopeks == 1


def test_sanitize_excel_cell_prevents_formula_injection():
    assert sanitize_excel_cell("=SUM(A1:A5)") == "'=SUM(A1:A5)"
    assert sanitize_excel_cell("+cmd|' /C calc'!A0").startswith("'")
    assert sanitize_excel_cell("Обычный товар") == "Обычный товар"


def test_api_parse_list_get_and_export_xlsx():
    res = client.post(
        "/api/documents/parse",
        json={
            "source_name": "pytest",
            "text": "Поставщик: =EVIL()\nСчёт № 12\nТовар A | 2 | 500.00\nИтого: 1000.00",
        },
    )
    assert res.status_code == 201
    created = res.json()
    doc_id = created["id"]
    assert created["status"] == "ok"
    assert created["calculated_total_rub"] == "1000.00"

    list_res = client.get("/api/documents")
    assert list_res.status_code == 200
    summary = list_res.json()
    assert summary["total_documents"] >= 1

    xlsx_res = client.get(f"/api/documents/{doc_id}/export.xlsx")
    assert xlsx_res.status_code == 200
    assert "spreadsheetml" in xlsx_res.headers["content-type"]

    wb = load_workbook(io.BytesIO(xlsx_res.content))
    ws = wb.active
    assert ws["B1"].value == "'=EVIL()"


def test_api_rejects_unparseable_document():
    res = client.post("/api/documents/parse", json={"text": "Просто случайный текст без строк"})
    assert res.status_code == 400


def test_api_upload_csv_and_xlsx_files():
    csv_bytes = "Поставщик: ООО Поставка\nСчёт № 55\nБумага A4; 10; 320.50\nИтого: 3205.00".encode("utf-8")
    res = client.post("/api/documents/upload", files={"file": ("invoice.csv", csv_bytes, "text/csv")})
    assert res.status_code == 201
    assert res.json()["status"] == "ok"
    assert res.json()["calculated_total_rub"] == "3205.00"

    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["Поставщик: ООО Тест"])
    ws.append(["Счёт № 88"])
    ws.append(["Услуга монтажа", 2, 1250])
    ws.append(["Итого: 2499.99"])
    buf = io.BytesIO()
    wb.save(buf)

    res_xlsx = client.post(
        "/api/documents/upload",
        files={"file": ("invoice.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert res_xlsx.status_code == 201
    assert res_xlsx.json()["status"] == "mismatch"
    assert res_xlsx.json()["diff_rub"] == "0.01"


def test_api_upload_rejects_unsupported_extension():
    res = client.post("/api/documents/upload", files={"file": ("virus.exe", b"MZ", "application/octet-stream")})
    assert res.status_code == 400
