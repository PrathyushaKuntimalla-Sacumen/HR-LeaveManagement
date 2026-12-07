# LeaveFlow — Leave Management API

A RESTful HR leave management API built with **FastAPI, SQLAlchemy, SQLite, and Pydantic**.

LeaveFlow allows employees to submit and manage leave requests, managers to approve or reject requests from their direct reports, and HR users to manage employee records, leave types, and holidays.

The project is implemented in reviewable stages, with a focus on authorization, data integrity, transactional consistency, concurrency safety, and automated testing.

---

## 1. Features

### Employee Management
- Create, retrieve, update, and delete employee records.
- Support three roles: `employee`, `manager`, and `hr`.
- Maintain reporting relationships through `manager_id`.
- Restrict employee visibility according to reporting relationships.

### Leave Management
- Submit leave requests.
- Update your own pending requests.
- Calculate working days automatically.
- Exclude weekends and configured holidays.
- Support requests spanning multiple calendar years.
- Prevent overlapping pending or approved leave requests.
- Validate leave balances before accepting requests.

### Approval Workflow
- Allow only the employee's direct manager to approve or reject a request.
- Allow employees to cancel their own pending requests before the leave start date.
- Deduct leave balances only after successful approval.
- Preserve request history through status transitions.
- Prevent duplicate or invalid workflow transitions.

### Leave Balances
- Maintain balances separately for each employee, leave type, and calendar year.
- Support configurable yearly allowances.
- Deduct balances only when a request is approved.
- Roll back the entire approval if the available balance is insufficient.

### Pagination and Filtering
- Paginate all list endpoints.
- Support repeatable status filters.
- Filter leave requests by employee and leave type.
- Filter requests using inclusive date windows that select overlapping requests.
- Enforce authorization scope independently of client-supplied filters.

### Reliability and Error Handling
- Use atomic write transactions with SQLite `BEGIN IMMEDIATE`.
- Enforce database constraints and foreign keys.
- Handle concurrent approval attempts safely.
- Return a consistent error response format.
- Return `503 DATABASE_BUSY` with `Retry-After: 1` when the database lock exceeds the configured busy timeout.

---

## 2. Technology Stack

| Technology | Purpose |
|---|---|
| Python 3.12 | Programming language |
| FastAPI | REST API framework |
| SQLAlchemy | ORM and database operations |
| SQLite | Database |
| Pydantic | Request and response validation |
| Uvicorn | ASGI server |
| pytest | Automated testing |
| HTTPX | API test client |

The project was developed and tested using the following versions:

| Package | Version |
|---|---|
| Python | 3.12.3 |
| FastAPI | 0.165.1 |
| Uvicorn | 0.55.0 |
| SQLAlchemy | 2.1.10 |
| Pydantic | 2.14.4 |
| pytest | 9.2.0 |
| HTTPX | 0.29.0 |

`requirements.txt` uses lower-bound dependency versions rather than exact pins.

---

## 3. Project Structure

```text
leaveflow/
├── app/
│   ├── __init__.py
│   ├── config.py
│   ├── database.py
│   ├── deps.py
│   ├── enums.py
│   ├── errors.py
│   ├── models.py
│   ├── schemas.py
│   ├── main.py
│   ├── routers/
│   │   ├── __init__.py
│   │   ├── _common.py
│   │   ├── _pagination.py
│   │   ├── employees.py
│   │   ├── leave_types.py
│   │   ├── holidays.py
│   │   ├── balances.py
│   │   └── leave_requests.py
│   └── services/
│       ├── working_days.py
│       ├── leave_requests.py
│       └── request_filters.py
│
├── scripts/
│   └── seed.py
│
├── tests/
│   ├── conftest.py
│   ├── test_docs.py
│   ├── test_transaction.py
│   ├── test_models.py
│   ├── test_schemas.py
│   ├── test_seed.py
│   ├── test_deps.py
│   ├── test_employees.py
│   ├── test_leave_types.py
│   ├── test_holidays.py
│   ├── test_balances.py
│   ├── test_leave_requests.py
│   ├── test_working_days.py
│   ├── test_leave_request_service.py
│   ├── test_workflow.py
│   ├── test_workflow_service.py
│   ├── test_concurrency.py
│   └── test_pagination.py
│
├── docs/
│   ├── DESIGN.md
│   ├── DEMO.md
│   └── CLAUDE_USAGE.md
│
├── .env.example
├── .gitignore
├── CLAUDE.md
├── requirements.txt
└── README.md
```

---

## 4. Prerequisites

- Python 3.11 or newer
- pip
- Unix-like shell (development was performed on Linux)

---

## 5. Installation and Setup

Clone the repository:

```bash
git clone <repository-url>
cd leaveflow
```

Create and activate a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

Install dependencies:

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
```

---

## 6. Configuration

The application supports the following optional environment variables:

| Variable | Default | Description |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./leaveflow.db` | SQLAlchemy database connection URL |
| `SQL_BUSY_TIMEOUT_MS` | `5000` | SQLite lock wait timeout in milliseconds |

Example:

```bash
DATABASE_URL="sqlite:///./hr.db" \
SQL_BUSY_TIMEOUT_MS=10000 \
uvicorn app.main:app --reload
```

See `.env.example` for the configuration template, if environment variables are being managed through a `.env` file.

---

## 7. Running the Application

Start the application from the project root:

```bash
uvicorn app.main:app --reload
```

The application creates the SQLite database schema at startup using SQLAlchemy's `Base.metadata.create_all`.

The default database file is:

```text
./leaveflow.db
```

### API Documentation

Once the application is running, access:

| Resource | URL |
|---|---|
| Swagger UI | http://127.0.0.1:8000/docs |
| ReDoc | http://127.0.0.1:8000/redoc |
| OpenAPI Schema | http://127.0.0.1:8000/openapi.json |

---

## 8. Seed Demo Data

The project includes an idempotent seed script to populate the database with sample employees, leave types, and holidays.

Run:

```bash
python -m scripts.seed
```

To reset the database and recreate the demo dataset:

```bash
python -m scripts.seed --reset
```

**Warning:** `--reset` deletes the existing SQLite database file and its data.

### Seeded Employees

| Employee | Role | Manager |
|---|---|---|
| `hr@example.com` | HR | — |
| `manager@example.com` | Manager | — |
| `alice@example.com` | Employee | `manager@example.com` |
| `bob@example.com` | Employee | `manager@example.com` |
| `nomgr@example.com` | Employee | None |

### Seeded Leave Types

| Leave Type | Yearly Allowance |
|---|---:|
| Annual | 20 days |
| Sick | 10 days |
| Casual | 7 days |

### Seeded Holidays

- 2026-01-01
- 2026-12-25
- 2027-01-01

The seed script inserts records through SQLAlchemy rather than an API endpoint because creating the initial HR user is not possible through the HR-only employee creation endpoint.

The script is idempotent and does not overwrite existing leave allowances.

---

## 9. Identity and Authorization

LeaveFlow identifies API callers using the `X-Employee-Id` HTTP header.

Example:

```http
X-Employee-Id: 2
```

The employee's role is retrieved from the database. Client-supplied roles are never trusted.

### Supported Roles

| Role | Permissions |
|---|---|
| Employee | View permitted records, submit and manage own leave requests |
| Manager | View permitted employee records and approve or reject requests from direct reports |
| HR | Manage employees, leave types, and holidays |

### Authorization Rules

- Employees can access their own records and permitted reporting relationships.
- Managers can access their direct reports but not skip-level employees.
- HR-only operations are protected by role guards.
- Only the employee's direct manager can approve or reject their request.
- HR cannot approve or reject leave requests.
- Resources outside the caller's permitted scope return `404` rather than `403`, preventing resource enumeration.

### Identity Errors

| Condition | Response |
|---|---|
| Missing, blank, or non-numeric employee ID | `401 MISSING_IDENTITY` |
| Numeric ID that does not match an employee | `401 UNKNOWN_EMPLOYEE` |

Authorization checks follow this order:

1. Identity validation
2. Authorization validation
3. Resource state validation

---

## 10. Leave Request Workflow

The supported workflow is:

```text
             ┌──────────┐
             │ PENDING  │
             └────┬─────┘
                  │
       ┌──────────┼──────────┐
       │          │          │
       ▼          ▼          ▼
  APPROVED     REJECTED   CANCELLED
```

### Workflow Rules

| Operation | Who can perform it? | Condition |
|---|---|---|
| Create | Employee | Valid leave dates and sufficient balance |
| Update | Request owner | Request must be pending |
| Approve | Direct manager | Request must be pending |
| Reject | Direct manager | Request must be pending |
| Cancel | Request owner | Request must be pending and leave must not have started |

Leave requests are cancelled rather than deleted so that request history is preserved.

There is no `DELETE /leave-requests/{id}` endpoint.

Cancellation is performed using:

```http
POST /leave-requests/{id}/cancel
```

### Balance Deduction

Leave balances are deducted only after approval.

Approval and balance deduction occur within the same database transaction. If any year's balance is insufficient, the entire transaction is rolled back and the request remains pending.

Every workflow transition uses a conditional update to prevent a decided request from being processed again.

---

## 11. Working-Day Calculation

Working days are calculated by excluding:

- Saturdays
- Sundays
- Configured holidays

Requests spanning multiple calendar years are split into separate yearly portions.

Each year's portion is validated against that year's leave balance.

Pending and approved requests are checked for overlapping date ranges to prevent duplicate leave bookings.

---

## 12. Pagination and Filtering

All list endpoints return a consistent paginated response.

Example:

```json
{
  "items": [],
  "total": 0,
  "page": 1,
  "page_size": 20,
  "pages": 0
}
```

Default pagination settings:

| Parameter | Default | Maximum |
|---|---:|---:|
| `page` | 1 | — |
| `page_size` | 20 | 100 |

The leave request list supports:

- `status` (repeatable)
- `leave_type_id`
- `employee_id`
- `from_date`
- `to_date`

Date-window filters use inclusive overlap semantics. A request is returned when its date range overlaps the requested date window.

Filters narrow the caller's authorized scope and cannot expand it.

**Breaking change:** `GET /employees`, `GET /leave-types`, and `GET /holidays` return a `Page[T]` envelope instead of a bare array.

---

## 13. Database Design

The application contains six database tables:

| Table | Purpose |
|---|---|
| `employees` | Employee information, roles, and reporting relationships |
| `leave_types` | Leave types and yearly allowances |
| `leave_balances` | Per-employee, per-type, per-year balances |
| `leave_requests` | Leave request dates, status, and decision information |
| `leave_request_days` | Working-day breakdown for each calendar year |
| `holidays` | Configurable non-working dates |

Database constraints, foreign keys, indexes, and transaction handling help maintain data integrity.

---

## 14. Concurrency Handling

SQLite write operations use an atomic `BEGIN IMMEDIATE` transaction helper.

This ensures that competing writers acquire the write lock before performing their operations.

The concurrency tests verify that:

- Two simultaneous approvals of the same request result in exactly one successful approval.
- The competing request receives a `409` response.
- The leave balance is deducted only once.
- A database lock exceeding the configured busy timeout returns `503 DATABASE_BUSY`.
- The response includes `Retry-After: 1`.

---

## 15. Running Automated Tests

Run the complete test suite:

```bash
python -m pytest
```

Each test uses its own temporary, file-backed SQLite database through `tests/conftest.py`. Tests do not modify the application's default database.

**Current test result: 336 passing tests.**

### Test Coverage

| Test Module | Coverage |
|---|---|
| `test_docs.py` | Documentation endpoints, error format, OpenAPI paths |
| `test_transaction.py` | Transaction commit and rollback |
| `test_models.py` | Database constraints, relationships, cascades |
| `test_schemas.py` | Pydantic validation |
| `test_seed.py` | Seed data and idempotency |
| `test_deps.py` | Identity, authorization, and list scope |
| `test_employees.py` | Employee CRUD and authorization |
| `test_leave_types.py` | Leave type CRUD and constraints |
| `test_holidays.py` | Holiday CRUD and validation |
| `test_balances.py` | Balance retrieval and allowance fallback |
| `test_leave_requests.py` | Request creation, updates, overlap, and balance rules |
| `test_working_days.py` | Weekend, holiday, and cross-year calculations |
| `test_leave_request_service.py` | Leave request business rules |
| `test_workflow.py` | Approval, rejection, cancellation, and rollback |
| `test_workflow_service.py` | Workflow transitions and balance deduction |
| `test_concurrency.py` | Concurrent operations and database lock handling |
| `test_pagination.py` | Pagination, filters, and date-window semantics |

The model tests verify the specific database constraint responsible for rejecting invalid writes, rather than simply checking that an `IntegrityError` occurred.

**Note:** Use `python -m pytest` to run the tests. The current `pytest.ini` does not configure the project root on `sys.path`, so invoking the bare `pytest` command may result in `ModuleNotFoundError: No module named 'app'`.

---

## 16. Implementation Status

The project is implemented in the following stages:

| Stage | Scope | Status |
|---|---|---|
| 1 | Project scaffolding, database configuration, error handling, app factory, FastAPI documentation | Implemented |
| 2 | ORM models, Pydantic schemas, seed script | Implemented |
| 3 | Identity and authorization dependencies | Implemented |
| 4 | Employee, leave type, holiday, and balance endpoints | Implemented |
| 5 | Working-day calculation, request creation and update | Implemented |
| 6 | Workflow transitions and approval | Implemented |
| 7 | Concurrency control hardening | Implemented |
| 8 | Pagination and filtering | Implemented |
| 9 | Documentation polish | Pending |

The implementation status describes the current codebase. Planned features are not represented as completed functionality.

---

## 17. Documentation

Additional project documentation:

| Document | Description |
|---|---|
| `DESIGN.md` | Architecture, key design decisions, trade-offs, and future improvements |
| `DEMO.md` | Five-minute project demonstration guide |
| `CLAUDE_USAGE.md` | Summary of Claude Code usage, delegated tasks, and manual corrections |
| `CLAUDE.md` | Project instructions, development commands, coding rules, and definition of done |

---

## 18. Out of Scope

The following features are not implemented in this submission:

- Team calendar
- Audit trail
- Carry-over of unused leave days
- Dockerfile
- Structured JSON logging with request IDs

These may be considered as future improvements.

---

## 19. License

This project was developed as an assignment. No open-source license has been specified.