from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, HTTPException, Query, Response, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.db import Document, LineItem, get_db, init_db
from app.exporter import build_document_xlsx
from app.parser import extract_text_from_file, kopeks_to_rub_str, parse_document_text

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="DocFlow",
    version="0.3.0",
    description="Сверка счетов и накладных с проверкой арифметики до 1 копейки, сравнением двух документов и выгрузкой в Excel.",
    lifespan=lifespan,
)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class ParseRequest(BaseModel):
    text: str = Field(..., min_length=5, description="Текст счёта, накладной или прайса")
    source_name: str = Field(default="manual_input", max_length=200)


class LineItemOut(BaseModel):
    id: int
    name: str
    quantity: int
    unit_price_rub: str
    line_total_rub: str


class DocumentOut(BaseModel):
    id: int
    source_name: str
    supplier: str
    invoice_number: str
    declared_total_rub: str | None
    calculated_total_rub: str
    diff_rub: str
    status: str
    parser_mode: str
    items: list[LineItemOut]


class SummaryOut(BaseModel):
    total_documents: int
    mismatched_documents: int
    total_amount_rub: str
    documents: list[DocumentOut]


class CompareRequest(BaseModel):
    left_doc_id: int = Field(..., ge=1)
    right_doc_id: int = Field(..., ge=1)


class CompareRowOut(BaseModel):
    name: str
    left_quantity: int | None
    right_quantity: int | None
    left_total_rub: str | None
    right_total_rub: str | None
    diff_rub: str
    status: str


class CompareOut(BaseModel):
    left_doc_id: int
    right_doc_id: int
    left_label: str
    right_label: str
    status: str
    total_diff_rub: str
    matched_count: int
    mismatched_count: int
    rows: list[CompareRowOut]


def _serialize_doc(doc: Document) -> DocumentOut:
    return DocumentOut(
        id=doc.id,
        source_name=doc.source_name,
        supplier=doc.supplier,
        invoice_number=doc.invoice_number,
        declared_total_rub=kopeks_to_rub_str(doc.declared_total_kopeks) if doc.declared_total_kopeks is not None else None,
        calculated_total_rub=kopeks_to_rub_str(doc.calculated_total_kopeks),
        diff_rub=kopeks_to_rub_str(doc.diff_kopeks),
        status=doc.status,
        parser_mode=doc.parser_mode,
        items=[
            LineItemOut(
                id=it.id,
                name=it.name,
                quantity=it.quantity,
                unit_price_rub=kopeks_to_rub_str(it.unit_price_kopeks),
                line_total_rub=kopeks_to_rub_str(it.line_total_kopeks),
            )
            for it in doc.items
        ],
    )


def _save_parsed(db: Session, text: str, source_name: str) -> DocumentOut:
    try:
        parsed = parse_document_text(text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    doc = Document(
        source_name=source_name[:200],
        supplier=parsed.supplier,
        invoice_number=parsed.invoice_number,
        declared_total_kopeks=parsed.declared_total_kopeks,
        calculated_total_kopeks=parsed.calculated_total_kopeks,
        diff_kopeks=parsed.diff_kopeks,
        status=parsed.status,
        parser_mode=parsed.parser_mode,
        raw_text=text,
        items=[
            LineItem(
                name=it.name,
                quantity=it.quantity,
                unit_price_kopeks=it.unit_price_kopeks,
                line_total_kopeks=it.line_total_kopeks,
            )
            for it in parsed.items
        ],
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)

    loaded = db.scalar(
        select(Document).options(selectinload(Document.items)).where(Document.id == doc.id)
    )
    assert loaded is not None
    return _serialize_doc(loaded)


@app.get("/", response_class=HTMLResponse)
def index_page() -> str:
    html_path = STATIC_DIR / "index.html"
    if not html_path.exists():
        return "<h1>DocFlow API</h1><p><a href='/docs'>Swagger</a></p>"
    return html_path.read_text(encoding="utf-8")


@app.get("/health")
def health(db: Session = Depends(get_db)) -> dict[str, Any]:
    count = db.scalar(select(func.count(Document.id))) or 0
    return {"status": "ok", "documents_count": count}


@app.post("/api/documents/parse", response_model=DocumentOut, status_code=201)
def parse_and_store(payload: ParseRequest, db: Session = Depends(get_db)) -> DocumentOut:
    return _save_parsed(db, payload.text, payload.source_name)


@app.post("/api/documents/upload", response_model=DocumentOut, status_code=201)
async def upload_and_store(file: UploadFile = File(...), db: Session = Depends(get_db)) -> DocumentOut:
    content = await file.read()
    try:
        text = extract_text_from_file(file.filename or "upload.txt", content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _save_parsed(db, text, file.filename or "upload")


@app.get("/api/documents", response_model=SummaryOut)
def list_documents(
    status: str | None = Query(default=None, pattern="^(ok|mismatch)$"),
    supplier: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> SummaryOut:
    stmt = select(Document).options(selectinload(Document.items))
    if status:
        stmt = stmt.where(Document.status == status)
    all_docs = list(db.scalars(stmt.order_by(Document.id.desc())))
    if supplier and supplier.strip():
        needle = supplier.strip().casefold()
        all_docs = [
            d for d in all_docs
            if needle in d.supplier.casefold() or needle in d.invoice_number.casefold()
        ]
    docs = all_docs[offset : offset + limit]
    total_count = db.scalar(select(func.count(Document.id))) or 0
    mismatched_count = db.scalar(select(func.count(Document.id)).where(Document.status == "mismatch")) or 0
    total_kopeks = db.scalar(select(func.coalesce(func.sum(Document.calculated_total_kopeks), 0))) or 0

    return SummaryOut(
        total_documents=int(total_count),
        mismatched_documents=int(mismatched_count),
        total_amount_rub=kopeks_to_rub_str(int(total_kopeks)),
        documents=[_serialize_doc(d) for d in docs],
    )


@app.get("/api/documents/{doc_id}", response_model=DocumentOut)
def get_document(doc_id: int, db: Session = Depends(get_db)) -> DocumentOut:
    doc = db.scalar(
        select(Document).options(selectinload(Document.items)).where(Document.id == doc_id)
    )
    if not doc:
        raise HTTPException(status_code=404, detail="Документ не найден")
    return _serialize_doc(doc)


@app.delete("/api/documents/{doc_id}", status_code=204)
def delete_document(doc_id: int, db: Session = Depends(get_db)) -> Response:
    doc = db.get(Document, doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Документ не найден")
    db.delete(doc)
    db.commit()
    return Response(status_code=204)


@app.post("/api/documents/compare", response_model=CompareOut)
def compare_documents(payload: CompareRequest, db: Session = Depends(get_db)) -> CompareOut:
    left = db.scalar(
        select(Document).options(selectinload(Document.items)).where(Document.id == payload.left_doc_id)
    )
    right = db.scalar(
        select(Document).options(selectinload(Document.items)).where(Document.id == payload.right_doc_id)
    )
    if not left or not right:
        raise HTTPException(status_code=404, detail="Один из документов не найден")

    def _index_items(doc: Document) -> dict[str, tuple[str, int, int]]:
        grouped: dict[str, tuple[str, int, int]] = {}
        for it in doc.items:
            key = " ".join(it.name.lower().split())
            if key in grouped:
                label, qty, total = grouped[key]
                grouped[key] = (label, qty + it.quantity, total + it.line_total_kopeks)
            else:
                grouped[key] = (it.name, it.quantity, it.line_total_kopeks)
        return grouped

    left_map = _index_items(left)
    right_map = _index_items(right)
    all_keys = list(dict.fromkeys([*left_map.keys(), *right_map.keys()]))

    rows: list[CompareRowOut] = []
    matched = 0
    mismatched = 0
    for key in all_keys:
        l_item = left_map.get(key)
        r_item = right_map.get(key)
        if l_item and r_item:
            diff = l_item[2] - r_item[2]
            is_same = diff == 0 and l_item[1] == r_item[1]
            status = "matched" if is_same else "mismatch"
            if is_same:
                matched += 1
            else:
                mismatched += 1
            rows.append(
                CompareRowOut(
                    name=l_item[0],
                    left_quantity=l_item[1],
                    right_quantity=r_item[1],
                    left_total_rub=kopeks_to_rub_str(l_item[2]),
                    right_total_rub=kopeks_to_rub_str(r_item[2]),
                    diff_rub=kopeks_to_rub_str(diff),
                    status=status,
                )
            )
        elif l_item:
            mismatched += 1
            rows.append(
                CompareRowOut(
                    name=l_item[0],
                    left_quantity=l_item[1],
                    right_quantity=None,
                    left_total_rub=kopeks_to_rub_str(l_item[2]),
                    right_total_rub=None,
                    diff_rub=kopeks_to_rub_str(l_item[2]),
                    status="only_in_left",
                )
            )
        else:
            assert r_item is not None
            mismatched += 1
            rows.append(
                CompareRowOut(
                    name=r_item[0],
                    left_quantity=None,
                    right_quantity=r_item[1],
                    left_total_rub=None,
                    right_total_rub=kopeks_to_rub_str(r_item[2]),
                    diff_rub=kopeks_to_rub_str(-r_item[2]),
                    status="only_in_right",
                )
            )

    total_diff = left.calculated_total_kopeks - right.calculated_total_kopeks
    overall = "ok" if mismatched == 0 and total_diff == 0 else "mismatch"
    return CompareOut(
        left_doc_id=left.id,
        right_doc_id=right.id,
        left_label=f"#{left.id} {left.supplier} ({left.invoice_number})",
        right_label=f"#{right.id} {right.supplier} ({right.invoice_number})",
        status=overall,
        total_diff_rub=kopeks_to_rub_str(total_diff),
        matched_count=matched,
        mismatched_count=mismatched,
        rows=rows,
    )


@app.get("/api/documents/{doc_id}/export.xlsx")
def export_document_xlsx(doc_id: int, db: Session = Depends(get_db)) -> Response:
    doc = db.scalar(
        select(Document).options(selectinload(Document.items)).where(Document.id == doc_id)
    )
    if not doc:
        raise HTTPException(status_code=404, detail="Документ не найден")

    content = build_document_xlsx(doc)
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="docflow-{doc.id}.xlsx"'},
    )
