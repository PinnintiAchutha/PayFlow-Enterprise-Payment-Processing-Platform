# PayFlow Installation & Local Setup Guide

## Prerequisites

- Python 3.12+
- Git 2.40+
- Optional: Docker & Docker Compose (for PostgreSQL + Redis stack)

## Local Setup (SQLite Development Mode)

```bash
python -m venv .venv
# Windows PowerShell
.venv\Scripts\Activate.ps1
# Linux / macOS
source .venv/bin/activate

pip install -r requirements.txt
copy config\.env.example .env
uvicorn app.main:app --app-dir backend --reload
```

Verify health endpoint:

```bash
curl http://127.0.0.1:8000/api/v1/health
```

## Running Automated Tests

```bash
python -m pytest --cov=backend/app --cov-report=term-missing
python -m ruff check backend
```
