# ParityLedger

**An audit-grade Financial Reconciliation & Dispute Engine** built with Django, PostgreSQL, LangGraph, and React.

ParityLedger is designed around one strict fintech rule: **LLMs never touch financial math.** Transaction matching and variance detection run on deterministic `Decimal` rules, while stateful AI agents investigate flagged anomalies, draft dispute memos, and pause at a human-in-the-loop (HITL) approval gate before anything is resolved.

---

## Architecture

The backend is split into three isolated Django apps with strict one-way boundaries:

```text
  [ Internal & Bank CSVs ]
             │
             ▼
    ┌─────────────────┐
    │     ledger/     │  Source of Truth: Idempotent ingestion, Decimal math,
    │  (PostgreSQL)   │  4 core tables, and strictly append-only AuditEvent log
    └────────┬────────┘
             │
             ▼
    ┌─────────────────┐
    │   reconciler/   │  Deterministic Math Engine (Zero LLMs):
    │  (Pure Python)  │  Exact matching, T+N timing lags, fee drift, duplicates
    └────────┬────────┘
             │
             ▼
    ┌─────────────────┐
    │    disputes/    │  5-Node LangGraph Workflow + PostgresSaver:
    │  (AI + HITL)    │  Triage → Evidence → Draft Memo → interrupt() → Finalize
    └─────────────────┘
```

---

## Core Database Schema (`ledger/`)

| Table | Purpose | Key Design Guarantees |
| :--- | :--- | :--- |
| **`LedgerEntry`** | Raw `INTERNAL` and `EXTERNAL` transactions | `DecimalField` (zero float drift), `raw_payload` JSONB, DB-level `UNIQUE(source, external_id)` for idempotency |
| **`ReconciliationRun`** | Batch execution metadata & KPI scorecard | Tracks `matched_count`, `discrepancy_count`, `total_variance_amount`, and run lifecycle |
| **`Discrepancy`** | Case file bridging math and AI/human review | Links nullable `internal_entry` / `external_entry`, typed anomaly classification, and `langgraph_thread_id` |
| **`AuditEvent`** | Immutable chronological timeline per case | Strictly append-only — blocks `UPDATE` and `DELETE` in both the ORM and Django Admin |

---

## Build-in-Public Progress

- [x] **Day 1 — Foundation & Schema:** Monorepo setup, Dockerized PostgreSQL 16, 3-app Django/DRF architecture (`ledger`, `reconciler`, `disputes`), 4 migrated core models, and read-safe Django Admin.
- [x] **Day 2 — Chaos Data & Idempotent Ingestion:**
  - Reproducible synthetic payment chaos generator (`scripts/generate_test_data.py`) injecting 6 real-world anomalies (`MISSING_IN_BANK`, `MISSING_IN_INTERNAL`, `AMOUNT_MISMATCH`, `FEE_VARIANCE`, `DUPLICATE_CHARGE`, `TIMING_LAG`).
  - 2-query idempotent bulk ingestion service (`ledger/services.py`) with in-batch + DB-level deduplication, UTF-8 BOM handling, and `log_audit_event()` helper.
  - Read-only & upload REST API mounted at `/api/ledger/` with `select_related` / `prefetch_related` N+1 protection.
- [ ] **Day 3 — Deterministic Matching Engine (`reconciler/`):** Multi-pass matching rules, automated `Discrepancy` creation, run trigger API, and `pytest` verification suite.
- [ ] **Days 4–5 — Stateful AI Investigation & HITL (`disputes/`):** 5-node LangGraph workflow with PostgreSQL checkpointing (`PostgresSaver`) and `interrupt()` human approval gates.
- [ ] **Days 6–7 — Operator Workbench (`frontend/`):** React + TypeScript UI for KPI scorecards, filterable discrepancy queue, evidence drawer, and Approve / Reject / Escalate controls.

---

## Tech Stack

* **Backend:** Python, Django, Django REST Framework (DRF)
* **Database & Infra:** PostgreSQL 16, Docker Compose
* **AI Orchestration *(Upcoming)*:** LangGraph (`PostgresSaver` checkpointing + `interrupt()` HITL)
* **Frontend *(Upcoming)*:** React, TypeScript (Vite)

---

## Currently Available API Endpoints

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `POST` | `/api/ledger/upload/` | Idempotent CSV upload (`source`: `INTERNAL` \| `EXTERNAL`, `file`: `.csv`) |
| `GET` | `/api/ledger/entries/` | List ledger entries (filterable by `?source=`, `?reference_id=`, `?status=`) |
| `GET` | `/api/ledger/runs/` | List reconciliation batch scorecards |
| `GET` | `/api/ledger/discrepancies/` | List discrepancies (filterable by `?run=`, `?status=`, `?severity=`, `?discrepancy_type=`) |
| `GET` | `/api/ledger/discrepancies/<uuid>/` | Case detail with nested `internal_entry`, `external_entry`, and `audit_events` |

---

## Local Setup

### 1. Clone & Start PostgreSQL
```bash
git clone [https://github.com/shivajichakravorty/parity-ledger.git](https://github.com/shivajichakravorty/parity-ledger.git)
cd parity-ledger
cp .env.example .env   # Fill in your Postgres & Django credentials
docker compose up -d
```

### 2. Backend Setup & Migrations
```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py runserver
```

### 3. Generate Synthetic Payment Chaos Data
From the repository root:
```bash
python scripts/generate_test_data.py
```
This generates `data/internal_ledger.csv` (48 rows) and `data/external_bank.csv` (48 rows) with all 6 discrepancy types baked in.

### 4. Test Idempotent CSV Ingestion
```bash
curl -X POST [http://127.0.0.1:8000/api/ledger/upload/](http://127.0.0.1:8000/api/ledger/upload/) \
  -F "source=EXTERNAL" \
  -F "file=@data/external_bank.csv"
```
Run the command a second time to verify idempotency:
```json
{
  "source": "EXTERNAL",
  "total_rows": 48,
  "inserted_count": 0,
  "skipped_count": 48,
  "error_count": 0,
  "errors": []
}
```
