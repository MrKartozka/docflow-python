# DocFlow

[![Tests](https://github.com/MrKartozka/docflow-python/actions/workflows/tests.yml/badge.svg)](https://github.com/MrKartozka/docflow-python/actions/workflows/tests.yml)
[![Live Demo](https://img.shields.io/badge/demo-docflow--python.vercel.app-0f766e)](https://docflow-python.vercel.app/)

Сервис на Python (FastAPI + SQL + Excel) для проверки счетов, накладных и прайсов.

## Что умеет
- Принимает файлы `.pdf`, `.xlsx`, `.csv`, `.txt` (до 5 МБ) или вставленный текст.
- Считает суммы строго в целых копейках (`Decimal` -> `int`), без ошибок округления `float`.
- Ловит расхождения между суммой строк и итогом документа до `0.01 ₽`.
- Сохраняет историю документов и позиций в SQL (`SQLAlchemy 2.0`: SQLite локально / PostgreSQL 16 в Docker).
- Выгружает отчёт в `.xlsx` с защитой от Excel Formula Injection (`=`, `+`, `-`, `@`).

## Стек
Python 3.12, FastAPI, SQLAlchemy 2.0, Pydantic, openpyxl, pypdf, pytest, Docker Compose (PostgreSQL 16).

## Локальный запуск
```bash
uv venv --python 3.12
uv pip install -e ".[dev]"
pytest -v
uvicorn app.main:app --reload --port 8000
```
Интерфейс: `http://127.0.0.1:8000/` · Swagger API: `http://127.0.0.1:8000/docs`

## Запуск с PostgreSQL в Docker
```bash
docker compose up --build
```
