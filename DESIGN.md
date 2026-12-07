# LeaveFlow — Design Note

This document explains the architecture, important design decisions, trade-offs, and future improvements of the LeaveFlow API.

## 1. Architecture

LeaveFlow is built using FastAPI, SQLAlchemy, SQLite, and Pydantic. The application uses a `create_app(settings)` factory, allowing tests to inject an isolated temporary database.

The application follows a lightweight layered architecture:

- **Routers (`app/routers/`)** — Handle HTTP requests, response serialization, endpoint-level authorization, and pagination.
- **Services (`app/services/`)** — Contain business logic, including working-day calculations, leave validation, request creation, and workflow transitions.
- **Models (`app/models.py`)** — Define SQLAlchemy database models and constraints.
- **Schemas (`app/schemas.py`)** — Define Pydantic request and response models.
- **Dependencies (`app/deps.py`)** — Handle identity resolution, role guards, and employee relationship checks.
- **Database (`app/database.py`)** — Configure the SQLAlchemy engine, session factory, and atomic write transactions.

I deliberately avoided adding repository, DTO-mapping, or additional dependency-injection layers. For the current application size, these would introduce extra abstraction without providing enough practical benefit.

### Working-Day Calculation

Working-day calculation is implemented as a pure function in `app/services/working_days.py`.

It accepts a date range and a set of holidays rather than accessing the database directly. This keeps the calculation independent of database operations and makes boundary cases easier to test.

Cross-year requests are handled by grouping working days by `date.year` while scanning the date range. This avoids requiring separate calculation logic for each calendar year.

### Database

The application uses file-backed SQLite through SQLAlchemy 2.x.

Important database settings include:

- `PRAGMA foreign_keys=ON` to enforce foreign-key constraints, which SQLite does not enable by default.
- `busy_timeout` to allow concurrent writers to wait for a database lock before failing.
- `BEGIN IMMEDIATE` to acquire the write lock before executing check-then-write operations.

The schema is created using `Base.metadata.create_all()` during application startup. Alembic migrations were not introduced because this is a greenfield assignment without an existing production schema to migrate.

---

## 2. Data Model

The application contains six database tables.

| Table | Responsibility |
|---|---|
| `employees` | Employee details, roles, and self-referencing manager relationship |
| `leave_types` | Leave type names and yearly allowances |
| `leave_balances` | Employee leave balances for each leave type and calendar year |
| `leave_requests` | Requested dates, status, decision information, and timestamps |
| `leave_request_days` | Working-day breakdown for each calendar year |
| `holidays` | Configurable non-working dates |

### Important Design Decisions

**1. Database constraints as a safety net**

Rules that can be represented at the database level are enforced using `CHECK`, `UNIQUE`, and foreign-key constraints.

Application services validate the rules first to provide meaningful API errors. Database constraints act as a final safeguard against invalid writes.

**2. Manager deletion protection**

The employee relationship uses `RESTRICT` and SQLAlchemy's `passive_deletes=True`.

Deleting a manager who has reports must fail rather than silently removing their reporting relationships.

**3. Per-year leave breakdown**

A leave request stores its working days separately for each calendar year in `leave_request_days`.

The sum of these yearly values represents `total_working_days`. The breakdown is authoritative for balance validation and deduction.

**4. Leave requests are never physically deleted**

Requests move through workflow statuses instead of being deleted. This preserves their history and allows the application to distinguish approved, rejected, and cancelled requests.

**5. Seed data through a script**

The initial HR user is created using `scripts/seed.py`, not an API endpoint.

This avoids introducing an insecure public mechanism for creating the first administrator account.

---

## 3. Business Rules

The following rules govern leave request creation and workflow operations:

1. The end date must be greater than or equal to the start date.
2. A request must contain at least one working day.
3. Saturdays, Sundays, and configured holidays are excluded.
4. An employee cannot have overlapping pending or approved leave requests.
5. Cross-year requests are split into calendar-year portions.
6. Each year's portion is validated against that year's leave balance.
7. Balance is checked during request creation and again during approval.
8. Leave is deducted only after successful approval.
9. Only the employee's direct manager can approve or reject a request.
10. Employees can cancel their own pending requests only before the leave start date.
11. Employees without an assigned manager cannot submit leave requests.

### Cross-Year Example

Consider a request from December 31, 2026, to January 5, 2027.

Assuming January 1, 2027, is configured as a holiday:

- 2026: 1 working day
- 2027: 2 working days
- Total: 3 working days

The balance is validated and deducted separately for each year.

---

## 4. Identity and Authorization

The API identifies callers using the `X-Employee-Id` request header.

The server retrieves the employee's role from the database. A role supplied by the client is never trusted.

Authorization checks follow this order:

1. Identity validation — `401`
2. Authorization validation — `403`
3. Resource and workflow state validation — `404` or `409`

The header must contain plain ASCII digits. This is stricter than Python's `int()` conversion, which accepts some additional numeric representations.

IDs outside SQLite's signed 64-bit integer range are rejected before reaching the database driver.

### Direct-Manager Authorization

Approval authority is determined by the employee's actual `manager_id` relationship, not simply by having the `manager` role.

A manager cannot approve requests belonging to:
- Their own employee record.
- Skip-level reports.
- Unrelated employees.

HR is not a fallback approver.

### Resource Visibility

Resources outside the caller's permitted employee scope return `404` instead of `403`.

This prevents callers from discovering whether inaccessible employee records exist.

The visibility model allows employees to see themselves and their direct reports, and managers to see their direct reports. It does not expose an employee's manager record through this scope.

List filters also operate within the caller's authorized scope and cannot expand it.

### Other Validation Decisions

- Duplicate checks exclude the record currently being edited.
- Email addresses are stored in lowercase and compared case-insensitively.

---

## 5. Leave Request Creation and Editing

### Creation

Request creation performs the following validations:

1. Verify that the employee has an assigned manager.
2. Calculate working days.
3. Reject ranges containing no working days.
4. Check for overlapping pending or approved requests.
5. Validate the available balance for every calendar year.

No balance is deducted during creation. Deduction happens only after approval.

### Editing

An employee can edit only their own pending request.

A PATCH request can update one date without requiring the other date. The existing stored date is used to construct the complete range, and all applicable rules are revalidated.

The request being edited is excluded from the overlap query to avoid self-conflicts.

Changing the leave type triggers a new balance validation against the selected leave type.

### Updating the Yearly Breakdown

The existing yearly breakdown rows are updated in place.

Replacing the entire collection could cause SQLAlchemy to execute INSERT statements before DELETE statements, violating the unique constraint on `(leave_request_id, year)`.

---

## 6. Approval Workflow

The supported workflow is:

`PENDING → APPROVED | REJECTED | CANCELLED`

Approval and rejection are restricted to the employee's direct manager. Cancellation is restricted to the request owner and is allowed only while the request is pending and before its start date.

### Balance Deduction

Approval deducts the stored per-year working-day breakdown rather than recalculating it.

This is intentional: if a holiday is added after a request has been submitted, the cost of the already-filed request should not unexpectedly change.

For the first approval of an employee, leave type, and calendar year combination, the application creates a balance row using the leave type's current allowance.

For subsequent approvals, the existing balance row is updated.

Rejection and cancellation do not affect the balance.

---

## 7. Transaction and Concurrency Handling

Approval is performed inside a single database write transaction.

The first important operation is a conditional update:

`UPDATE ... WHERE status = 'PENDING'`

Only the transaction that successfully changes the status can proceed with balance deduction.

If another request has already changed the status, the conditional update matches zero rows and the operation returns `409`.

### Atomic Balance Deduction

Each balance deduction is also conditional:

`used_days + requested_days <= allowance`

If any year's balance is insufficient, the transaction is rolled back. This ensures that neither the request status nor any partially updated balance is committed.

### Why Both Locking and Conditional Updates?

The implementation uses two protections:

- `BEGIN IMMEDIATE` serializes SQLite write transactions.
- Conditional updates ensure that workflow transitions are valid at the database operation level.

These protections overlap. The thread-based tests verify the resulting concurrency behavior, although they do not independently prove the necessity of both mechanisms.

The conditional status update also protects against stale reads. The preceding workflow validation provides a clearer error message but is not the final enforcement mechanism.

Because the conditional update bypasses SQLAlchemy's ORM identity map, the application re-reads the request before building the response.

### Database Lock Handling

If another writer holds the database lock beyond the configured `busy_timeout`, SQLite raises an `OperationalError`.

The application maps the recognized lock-contention case to:

- HTTP `503 Service Unavailable`
- Error code `DATABASE_BUSY`
- Header `Retry-After: 1`

Other operational database errors are not incorrectly classified as lock contention.

Unexpected integrity errors are mapped to `409 CONSTRAINT_VIOLATION` as a defensive fallback.

---

## 8. Pagination and Filtering

All list endpoints return a consistent `Page[T]` response:

`{items, total, page, page_size, pages}`

Pagination logic is centralized in `app/routers/_pagination.py` to keep behavior consistent across endpoints.

- Default page size: 20
- Maximum page size: 100
- `pages` is derived from the filtered total.
- Requests for pages beyond the available range return `200` with an empty `items` list.

### Filtering Rules

The leave request list supports status, leave type, employee, and date-window filters.

Filters narrow the caller's existing authorized scope; they never widen it.

Date-window filtering uses inclusive overlap semantics. A request is included if any part of its date range overlaps the requested window.

The total count is calculated from the same filtered query used to retrieve the page, so it represents the matching records visible to the caller rather than the entire database.

---

## 9. Trade-offs

| Decision | Benefit | Trade-off |
|---|---|---|
| SQLite | Simple setup and no separate database server | Limited write concurrency compared with server databases |
| Calendar-based overlap | Simple and conservative conflict detection | Requests sharing only weekends or holidays still conflict |
| Deduction on approval | Balance reflects approved leave only | Approval can fail if another request consumes the available balance first |
| Stored yearly breakdown | Preserves the original request cost | Later holiday changes do not recalculate existing requests |
| No repository layer | Less abstraction and easier navigation | Routers and services depend directly on SQLAlchemy sessions |
| `create_all()` instead of migrations | Simple greenfield setup | Does not provide a production schema migration strategy |
| Identity header | Simple assignment-level identity mechanism | Does not provide real authentication or secure identity verification |

---

## 10. Limitations and Next Steps

The current implementation is designed for the assignment scope and is not yet a production-ready HR platform.

### Current Limitations

- Identity is based on `X-Employee-Id`; authentication is not implemented.
- Database schema changes are not managed through migrations.
- No team calendar is available.
- No audit trail is maintained.
- Unused leave carry-over is not supported.
- No Dockerfile is included.
- Structured JSON logging with request IDs is not implemented.

### Future Improvements

If development continued, I would prioritize:

1. **Authentication:** Replace the identity header with a secure authentication mechanism and derive employee identity from the authenticated user.
2. **Database migrations:** Introduce Alembic to manage schema changes safely.
3. **Audit trail:** Record important actions such as request creation, approval, rejection, and cancellation.
4. **Team calendar:** Provide a calendar view of employee leave.
5. **Deployment:** Add Docker support and structured logging with request IDs.

The immediate priority would be authentication and database migrations before expanding the feature set.

---

## Conclusion

The main design goal of LeaveFlow is to maintain consistent leave data while enforcing employee relationships and approval rules.

The most important engineering decisions are the use of database constraints, stored per-year leave breakdowns, conditional workflow updates, and atomic write transactions. Together, these help prevent invalid state transitions, duplicate approvals, and incorrect leave balance deductions.