from __future__ import annotations

import io

import pytest
from openpyxl import Workbook, load_workbook

from app.exporter import sanitize_excel_cell
from app.parser import kopeks_to_rub_str, parse_document_text, rub_to_kopeks


@pytest.mark.parametrize(
    ("raw", "expected_kopeks", "expected_str"),
    [
        ("1 250,50 ₽", 125050, "1250.50"),
        ("0.01", 1, "0.01"),
        ("0", 0, "0.00"),
        ("999 999,99", 99999999, "999999.99"),
        ("42.5", 4250, "42.50"),
    ],
)
def test_kopeks_conversion_exact_without_float_drift(raw: str, expected_kopeks: int, expected_str: str):
    assert rub_to_kopeks(raw) == expected_kopeks
    assert kopeks_to_rub_str(expected_kopeks) == expected_str


def test_kopeks_negative_formatting():
    assert kopeks_to_rub_str(-1) == "-0.01"
    assert kopeks_to_rub_str(-1050) == "-10.50"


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


@pytest.mark.parametrize(
    ("cell", "expected_prefix"),
    [
        ("=SUM(A1:A5)", "'="),
        ("+cmd|' /C calc'!A0", "'+"),
        ("-100+200", "'-"),
        ("@SUM(1,2)", "'@"),
    ],
)
def test_sanitize_excel_cell_prevents_formula_injection(cell: str, expected_prefix: str):
    assert sanitize_excel_cell(cell).startswith(expected_prefix)


def test_sanitize_excel_cell_keeps_regular_text():
    assert sanitize_excel_cell("Обычный товар") == "Обычный товар"


def test_api_parse_list_get_and_export_xlsx(client):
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


def test_api_filters_and_delete_crud(client):
    res_ok = client.post(
        "/api/documents/parse",
        json={
            "source_name": "filter_ok",
            "text": "Поставщик: ООО ФильтрОк\nСчёт № 701\nПозиция 1 | 1 | 100.00\nИтого: 100.00",
        },
    )
    res_bad = client.post(
        "/api/documents/parse",
        json={
            "source_name": "filter_bad",
            "text": "Поставщик: ООО ФильтрОшибка\nСчёт № 702\nПозиция 1 | 1 | 100.00\nИтого: 99.00",
        },
    )
    assert res_ok.status_code == 201
    assert res_bad.status_code == 201
    bad_id = res_bad.json()["id"]

    filtered = client.get("/api/documents", params={"status": "mismatch", "supplier": "ФильтрОшибка"})
    assert filtered.status_code == 200
    ids = [d["id"] for d in filtered.json()["documents"]]
    assert bad_id in ids
    assert res_ok.json()["id"] not in ids

    del_res = client.delete(f"/api/documents/{bad_id}")
    assert del_res.status_code == 204
    assert client.get(f"/api/documents/{bad_id}").status_code == 404
    assert client.delete(f"/api/documents/{bad_id}").status_code == 404


def test_api_compare_two_documents_detects_mismatches(client):
    left = client.post(
        "/api/documents/parse",
        json={
            "source_name": "invoice",
            "text": (
                "Поставщик: ООО Поставка\nСчёт № 10\n"
                "Бумага A4 | 10 | 320.00\n"
                "Скрепки | 5 | 50.00\n"
                "Итого: 3450.00"
            ),
        },
    ).json()

    right = client.post(
        "/api/documents/parse",
        json={
            "source_name": "waybill",
            "text": (
                "Поставщик: ООО Поставка\nНакладная № 10\n"
                "Бумага A4 | 10 | 320.00\n"
                "Скрепки | 4 | 50.00\n"
                "Доставка | 1 | 500.00\n"
                "Итого: 3900.00"
            ),
        },
    ).json()

    cmp_res = client.post(
        "/api/documents/compare",
        json={"left_doc_id": left["id"], "right_doc_id": right["id"]},
    )
    assert cmp_res.status_code == 200
    body = cmp_res.json()
    assert body["status"] == "mismatch"
    assert body["matched_count"] == 1
    assert body["mismatched_count"] == 2
    assert body["total_diff_rub"] == "-450.00"

    by_name = {r["name"]: r for r in body["rows"]}
    assert by_name["Бумага A4"]["status"] == "matched"
    assert by_name["Скрепки"]["status"] == "mismatch"
    assert by_name["Доставка"]["status"] == "only_in_right"


def test_api_compare_missing_document_returns_404(client):
    res = client.post("/api/documents/compare", json={"left_doc_id": 999999, "right_doc_id": 999998})
    assert res.status_code == 404


def test_api_rejects_unparseable_document(client):
    res = client.post("/api/documents/parse", json={"text": "Просто случайный текст без строк"})
    assert res.status_code == 400


def test_api_upload_csv_and_xlsx_files(client):
    csv_bytes = "Поставщик: ООО Поставка\nСчёт № 55\nБумага A4; 10; 320.50\nИтого: 3205.00".encode("utf-8")
    res = client.post("/api/documents/upload", files={"file": ("invoice.csv", csv_bytes, "text/csv")})
    assert res.status_code == 201
    assert res.json()["status"] == "ok"
    assert res.json()["calculated_total_rub"] == "3205.00"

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


def test_api_upload_rejects_unsupported_extension(client):
    res = client.post("/api/documents/upload", files={"file": ("virus.exe", b"MZ...", "application/octet-stream")})
    assert res.status_code == 400
