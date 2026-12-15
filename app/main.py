from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, HTTPException, Response, UploadFile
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
    version="0.2.0",
    description="Сверка счетов и накладных с проверкой арифметики до 1 копейки и выгрузкой в Excel.",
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
def list_documents(db: Session = Depends(get_db)) -> SummaryOut:
    docs = list(
        db.scalars(
            select(Document).options(selectinload(Document.items)).order_by(Document.id.desc()).limit(50)
        )
    )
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
