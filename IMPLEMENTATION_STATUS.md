# LeaveFlow — Implementation Status

What exists **right now**, verified on 2026-12-05 by running the suite and
inspecting the built app. Nothing here is planned-or-hoped; anything unbuilt is
listed as unbuilt.

**Stage 8 is implemented. Next is Stage 9 (documentation polish).**

For background and the working agreement, see `PROJECT_CONTEXT.md`.

---

## 1. Stage table

| Stage | Scope | Status |
|---|---|---|
| 1 | Scaffolding, database configuration, error handling, app factory, FastAPI docs | **Implemented** |
| 2 | ORM models, Pydantic schemas, seed script | **Implemented** |
| 3 | Identity and authorization dependencies | **Implemented** |
| 4 | Employee / leave-type / holiday / balance endpoints | **Implemented** |
| 5 | Working-day calculation, request creation and update | **Implemented** |
| 6 | Workflow transitions and approval | **Implemented** |
| 7 | Concurrency control hardening | **Implemented** |
| 8 | Pagination and filtering | **Implemented** |
| 9 | Documentation polish | Not started — next |

---

## 2. Verified state

| Check | Result |
|---|---|
| `python -m pytest` | **336 passed**, 2 warnings, 42.4 s |
| Per file | pagination 28, concurrency 13, workflow 28, workflow service 14, leave requests 34, working days 12, leave-request service 12, employees 41, leave types 19, holidays 17, balances 15, deps 42, docs 7, models 25, schemas 19, seed 5, transaction 5 |
| Concurrency tests, run 8× | passed every time (checked for flakiness, not just once) |
| Warnings | Both third-party: FastAPI `opentelemetry._logs` deprecation; Starlette suggesting `httpx2` |
| `GET /docs`, `/redoc`, `/openapi.json` | 200 |
| Business paths in OpenAPI | **12**, unchanged in Stage 8 (the new list shares the `/leave-requests` path) |
| Tables registered on `Base.metadata` | 6 |
| Local `./leaveflow.db` | tables created, **0 rows** (never seeded in this checkout) |
| Seed script, temp DB, run twice | 5 employees, 3 types, 3 holidays both times (idempotent) |
| Git | branch `master`, no commits, all files untracked |

---

## 2b. Endpoint surface (Stage 4)

| Method & path | Guard | Success |
|---|---|---|
| `POST /employees` | HR | 201 |
| `GET /employees` | identity | 200, scoped to self + direct reports (HR: all) |
| `GET /employees/{employee_id}` | identity | 200, or **404** if out of scope |
| `PATCH /employees/{employee_id}` | HR | 200 |
| `DELETE /employees/{employee_id}` | HR | 204 |
| `POST /leave-types` | HR | 201 |
| `GET /leave-types` | identity | 200 |
| `GET /leave-types/{leave_type_id}` | identity | 200 |
| `PATCH /leave-types/{leave_type_id}` | HR | 200 |
| `DELETE /leave-types/{leave_type_id}` | HR | 204 |
| `POST /holidays` | HR | 201 |
| `GET /holidays` | identity | 200 |
| `GET /holidays/{holiday_id}` | identity | 200 |
| `PATCH /holidays/{holiday_id}` | HR | 200 |
| `DELETE /holidays/{holiday_id}` | HR | 204 |
| `GET /employees/{employee_id}/balances?year=` | identity | 200, one row per leave type |

### Stage 5 additions

| Method & path | Guard | Success | Notes |
|---|---|---|---|
| `POST /leave-requests` | identity + a manager assigned | 201 `LeaveRequestRead` | creates `PENDING`; computes the per-year breakdown; checks overlap and balance |
| `PATCH /leave-requests/{request_id}` | identity, owner only, `PENDING` only | 200 `LeaveRequestRead` | merges one date with the stored other and re-validates |

Error codes introduced in Stage 4: `EMPTY_UPDATE`, `NULL_FIELD`,
`INVALID_MANAGER`, `UNKNOWN_MANAGER` (400); `EMAIL_IN_USE`, `NAME_IN_USE`,
`HOLIDAY_EXISTS`, `EMPLOYEE_IS_MANAGER`, `EMPLOYEE_HAS_LEAVE_RECORDS`,
`LEAVE_TYPE_IN_USE` (409).

### Stage 6 additions

| Method & path | Guard | Success | Notes |
|---|---|---|---|
| `POST /leave-requests/{request_id}/approve` | direct manager | 200 | conditional status flip, then per-year deduction |
| `POST /leave-requests/{request_id}/reject` | direct manager | 200 | no balance change |
| `POST /leave-requests/{request_id}/cancel` | owner, before start date | 200 | no balance change |

Error codes introduced in Stage 5: `NO_MANAGER_ASSIGNED`, `NO_WORKING_DAYS`
(422); `LEAVE_OVERLAP`, `INSUFFICIENT_BALANCE`, `INVALID_DATE_RANGE`,
`NOT_PENDING` (409).

Error codes introduced in Stage 6: `CANNOT_CANCEL_STARTED`, `ALREADY_DECIDED`
(409). `NOT_PENDING` and `FORBIDDEN` are reused by the decision endpoints.

Error codes introduced in Stage 7: `DATABASE_BUSY` (503, with `Retry-After: 1`)
and `CONSTRAINT_VIOLATION` (409, a last-resort backstop). No new endpoints.

### Stage 8 changes

**Breaking change, as planned since Stage 4:** `GET /employees`,
`GET /leave-types` and `GET /holidays` now return `Page[T]`
(`{items, total, page, page_size, pages}`) instead of a bare array. Stage 4's
own documentation flagged this.

| Change | Behaviour |
|---|---|
| `GET /leave-requests` | **new**; scoped, paginated, filtered |
| `page`, `page_size` on all four lists | defaults 1 / 20; `page_size` capped at 100; out of range → 422 |
| `status` (repeatable), `leave_type_id`, `employee_id` | filters; the last *narrows* scope only, never widens it |
| `from_date`, `to_date` | **overlap** semantics, inclusive at both ends; reversed window → 422 `INVALID_DATE_RANGE` |
| A page past the end | `200` with `items: []`, not 404 |

New error code: `INVALID_DATE_RANGE` (422) on the list endpoint. `page`/
`page_size` bounds reuse `VALIDATION_ERROR`.

---

## 3. Files that exist

```
app/config.py      45 lines   Settings dataclass, OpenAPI title/version/description
app/database.py    84 lines   Base, make_engine (SQLite pragmas), session factory,
                              write_transaction (BEGIN IMMEDIATE)
app/deps.py        194 lines   get_db, get_current_employee, require_roles/require_hr,
                              is_self, is_direct_manager, visible_employee_ids
app/enums.py       22 lines   Role, LeaveStatus
app/errors.py      92 lines   DomainError hierarchy, error_body, handlers
app/main.py        49 lines   create_app factory, lifespan create_all, ASGI app
app/models.py     238 lines   six ORM models with CHECK/UNIQUE/FK constraints
app/schemas.py    182 lines   StrictModel, ORMModel, create/update/read schemas, Page[T]
app/services/                 Stage 5 domain rules
  __init__.py                  package docstring
  working_days.py               pure working-day count, split per calendar year
  leave_requests.py             manager/overlap/balance rules, breakdown attach
app/routers/                  HTTP surface
  __init__.py                   aggregate api_router
  _common.py       51 lines    changes() (empty/null PATCH guard), get_or_404
  employees.py    181 lines    employee CRUD, delete guards, list scope
  leave_types.py  130 lines    leave-type CRUD, reference guard
  holidays.py     105 lines    holiday CRUD
  balances.py      71 lines    per-type balance read with fallback
  leave_requests.py            create + patch, owner/status guards
scripts/seed.py   108 lines   idempotent demo dataset, --reset
tests/conftest.py 180 lines   per-test temp DB, client, 5 factories, auth helper
tests/test_deps.py           42 tests
tests/test_docs.py            7 tests
tests/test_transaction.py     5 tests
tests/test_models.py         25 tests
tests/test_schemas.py        19 tests
tests/test_seed.py            5 tests
tests/test_employees.py      41 tests
tests/test_leave_types.py    19 tests
tests/test_holidays.py       17 tests
tests/test_balances.py       15 tests
tests/test_leave_requests.py         34 tests
tests/test_working_days.py           12 tests
tests/test_leave_request_service.py  12 tests
tests/test_workflow.py               28 tests
tests/test_workflow_service.py       14 tests
tests/test_concurrency.py            13 tests
app/routers/_pagination.py           81 lines   page/page_size params, paginate(), build_page()
app/services/request_filters.py      50 lines   overlap-window and status/type/employee filters
tests/test_pagination.py             28 tests
```

**Not present:** approval, rejection and cancellation logic (Stage 6); any
leave-request list endpoint or pagination (Stage 8).

### Schema, as registered

| Table | Columns |
|---|---|
| `employees` | id, name, email, role, manager_id, created_at |
| `leave_types` | id, name, yearly_allowance |
| `leave_balances` | id, employee_id, leave_type_id, year, allowance, used_days |
| `leave_requests` | id, employee_id, leave_type_id, start_date, end_date, total_working_days, reason, status, decided_by, decided_at, created_at, updated_at |
| `leave_request_days` | id, leave_request_id, year, working_days |
| `holidays` | id, date, name |

---

## 4. Stage 3: what was built
### `app/deps.py`

| Name | Behaviour |
|---|---|
| `get_db` | Yields a session per request from `app.state.session_factory`, closes it in `finally` (including when the route raises). Never commits. |
| `get_current_employee` | Reads `X-Employee-Id`. Missing / blank / non-ASCII-digit → 401 `MISSING_IDENTITY`. Numeric but unmatched, or out of SQLite's 64-bit range → 401 `UNKNOWN_EMPLOYEE`. |
| `require_roles(*roles)` | Dependency factory; compares `employee.role` from the DB against the allowed set, else 403 `FORBIDDEN`. |
| `require_hr` | `require_roles(Role.HR)`. |
| `is_self(actor, other)` | Identity comparison by id. |
| `is_direct_manager(actor, employee)` | True only when `employee.manager_id == actor.id` and actor ≠ employee. False for self, skip-level, unrelated staff, and HR. |
| `visible_employee_ids(db, actor)` | HR → every id; otherwise `{actor.id} ∪ direct reports`, sorted. |

### Three defects found while testing Stage 3, fixed and covered

1. **`OverflowError` → 500.** `X-Employee-Id: 999…` (30 digits) reached
   `Session.get`, whose parameter binding raised
   `OverflowError: Python int too large to convert to SQLite INTEGER`. The id is
   now range-checked against SQLite's signed 64-bit bounds before the query and
   rejected as 401. The oversized value is not echoed into the detail, since it
   may be arbitrarily long.
2. **Loose integer parsing.** `int("1_0")` is 10 and `int("١٢")` is 12, so a
   header could resolve to an employee it does not literally name. The parser now
   requires `raw.isascii() and raw.isdigit()`. Negative values, `+1`, floats, and
   scientific notation are refused for the same reason: an id is a bare
   identifier, not an arithmetic expression.
3. **`int()` length limit → 500.** A 5000-digit header passes the digit check,
   then `int()` itself raises `ValueError: Exceeds the limit (4300 digits)`.
   Uncaught, that is a 500. Its length is now bounded *after* stripping
   insignificant leading zeros, so `"0"*40 + "1"` still resolves to employee 1
   while a 5000-digit value is refused. This was found only because the first two
   fixes prompted a deliberate boundary sweep — the earlier fix had moved the
   failure rather than removed it.

All three were found by probing the dependency directly, not by a pre-existing
test. Each now has parametrised coverage.

### Verification beyond the assertions

Seven deliberate defects were injected into `deps.py` one at a time, and every
one was caught by the new tests:

| Injected defect | Tests failed |
|---|---|
| Role check removed | 5 |
| `is_direct_manager` widened to accept anyone | 4 |
| Manager list scope widened to all employees | 3 |
| 64-bit range guard removed | 1 |
| ASCII-digit guard removed | 7 |
| Digit-length guard removed | 1 |
| Leading-zero normalisation dropped | 1 |

`deps.py` was restored and verified byte-identical with `diff` each time.

---

## 4b. Stage 4: what was built

Four routers, ~555 lines, wired into `create_app` with one `include_router` call.
No service layer: Stage 4 contains no domain rules, only HTTP plumbing and the
guard queries the brief asked for.

| Rule | Where | Behaviour |
|---|---|---|
| Writes are HR-only | `require_hr` on every POST/PATCH/DELETE | 403 `FORBIDDEN` |
| Reads are scoped | `visible_employee_ids` | 404 for out-of-scope records |
| Employee delete blocked by reports | `employees.py` | 409 `EMPLOYEE_IS_MANAGER` |
| Employee delete blocked by leave history | `employees.py` | 409 `EMPLOYEE_HAS_LEAVE_RECORDS`, covers requester **and** approver |
| Leave-type delete blocked while referenced | `leave_types.py` | 409 `LEAVE_TYPE_IN_USE` (requests or balances) |
| Duplicate detection excludes the edited row | all three PATCH handlers | so re-sending a current value is not a self-conflict |

Every mutation runs inside `write_transaction` (`BEGIN IMMEDIATE`), so the
duplicate pre-checks cannot race. `leave_balances` cascades on employee delete and
is treated as derived state, not history.

### Three defects found while implementing Stage 4, fixed and covered

1. **`HolidayUpdate` could not be defined at all.** A field named `date` shadows
   the imported `date` type inside the class body, and Pydantic evaluates the
   annotation `date | None` against that namespace — `TypeError: unsupported
   operand type(s) for |: 'NoneType' and 'NoneType'` at import, which broke all
   101 existing tests at collection. Fixed with a module-level `_Date = date`
   alias. Found immediately because the whole suite ran after wiring.
2. **`date` would have been a required field.** In Pydantic v2 an `X | None`
   annotation without a default is required, so a name-only PATCH would 422.
   Fixed with `= None`; `test_name_only_update_proves_date_is_optional` pins it.
3. **`decided_by` would have produced a 500.** The delete guard originally checked
   only `employee_id`; the approver's FK is also `RESTRICT`, so deleting an
   approver would have raised `IntegrityError`. Fixed before any test exercised it,
   and covered by two tests.

### Verification beyond the assertions

- The full suite was run after wiring the routers and before writing any tests, so
  the 101-test regression was caught at the point of change.
- Each of the four new test files passes in isolation as well as in the suite.
- `pyflakes` is clean on `app/` and `tests/` apart from the pre-existing
  `app/main.py:15 'app.models' imported but unused` (intentional, `# noqa`).
- Live check of the built app: `/openapi.json` lists exactly 7 paths, and
  `GET /employees` without a header returns `401 MISSING_IDENTITY`.

**Not performed:** the planned mutation check on the two delete guards. The edits
that remove an authorization guard were refused by the permission classifier
(reason: security-weakening edit), which is the correct behaviour. The guards are
covered by six tests, but their non-vacuity was not demonstrated by mutation in
this stage. See §5.

---

## 4c. Stage 5: what was built

Two new pieces: a pure calculation module and a service module holding the rules
that must hold before a request is decided. The router stays thin.

| Rule | Where | Behaviour |
|---|---|---|
| Weekends and holidays are not counted | `services/working_days.py` | pure function; takes holiday dates as a set |
| Cross-year split | same | returns `{year: days}`, omitting years with none |
| Employee needs a manager | `services/leave_requests.py` | 422 `NO_MANAGER_ASSIGNED` |
| At least one working day | same | 422 `NO_WORKING_DAYS` (otherwise a DB `CHECK` would 500) |
| No overlap with own PENDING/APPROVED leave | same | 409 `LEAVE_OVERLAP`; calendar-based, not working-day-based |
| Balance checked at creation | same | 409 `INSUFFICIENT_BALANCE`, per year, stored row winning over the type's allowance |
| Only the owner may edit, and only while PENDING | `routers/leave_requests.py` | 403 / 409 `NOT_PENDING` |
| A PATCH merges one date with the stored other | router | reversed merged range → 409 `INVALID_DATE_RANGE` |

Balances are **not** deducted at creation — that is the requirement's "deducted
on approval", and Stage 6 repeats the check atomically.

### `app/errors.py` fixed

`RequestValidationError` bodies now pass through `jsonable_encoder`, so a
`model_validator` failure is a **422** rather than a **500**. This was open
issue 1; Stage 5 is the first stage to route such a failure through HTTP.
`test_cross_field_validator_failure_is_422_not_500` and
`test_create_with_reversed_dates_is_422_not_500` pin it.

### Defects found while implementing Stage 5, fixed and covered

1. **PATCH of an unchanged year raised `IntegrityError` → 500.** Replacing
   `request.days` with a fresh list made SQLAlchemy INSERT the new
   `leave_request_days` row before DELETEing the old one, violating
   `uq_leave_request_days_request_year`. `attach_breakdown` now updates existing
   rows in place and only adds/removes the ones that changed. Found by probing
   PATCH before any test existed for it.
2. **The test scenario gave the manager no manager**, so the "another
   employee's leave does not block" test got 422 `NO_MANAGER_ASSIGNED` instead
   of 201. The fixture now gives the manager a director; this was a test-data
   error, not an application bug, but it confirmed the no-manager rule fires for
   managers too.

### Verification beyond the assertions

Six deliberate defects were injected into the two service modules one at a
time; every one was caught by the new tests:

| Injected defect | Result |
|---|---|
| Weekend/holiday filter removed from the day scan | caught |
| Overlap query's date-intersection condition removed | caught |
| Balance check disabled | caught |
| Manager requirement disabled | caught |
| In-place breakdown update disabled | caught (`IntegrityError`) |
| Self-exclusion in the overlap query removed | caught |

Both files were restored and verified byte-identical with `diff`.

---

## 4d. Stage 6: what was built

The decision workflow. No new module: the rules joined `services/leave_requests.py`
and the three endpoints joined `routers/leave_requests.py`.

| Rule | Where | Behaviour |
|---|---|---|
| Only a PENDING request can be decided | `ensure_decidable` | 409 `NOT_PENDING` |
| Only the direct manager decides | `ensure_may_decide` | 403; HR is not a fallback |
| Status flip is race-safe | `transition` | conditional `UPDATE … WHERE status='PENDING'`; a loser returns False → 409 `ALREADY_DECIDED` |
| Cancellation is owner-only and pre-start | router + `ensure_cancellable` | 403 for a non-owner; 409 `CANNOT_CANCEL_STARTED` once started |
| Cancellation is race-safe | `transition(not_before=today)` | the date condition is part of the same UPDATE |
| Approval deducts per year | `deduct_balance` | creates the balance row or conditionally increments `used_days` |
| A shortfall rolls back | `write_transaction` | status change and every deduction are one transaction |

**The deduction uses the request's stored breakdown**, not a recomputation. A
holiday added after filing would otherwise change what an already-filed request
costs. Pinned by `test_approval_uses_the_stored_breakdown_not_a_recomputation`.

**The conditional UPDATE bypasses the ORM identity map**
(`synchronize_session=False`), so the response is built from a re-read row
(`_reload`). Without it a second approval would echo a stale `PENDING` status.

### Defects and test-authoring errors in Stage 6

1. **Two probe scripts mis-assumed balance at creation.** The first tried to
   create a 5-day request against a 3-day balance and got 409 at *creation*,
   which is Stage 5 working correctly. The probe was rewritten to shrink the
   balance *after* filing, which is the only way to reach the approval-time
   check. No application change.
2. **One test expected 404 where 403 is correct.** `test_hr_is_not_a_fallback_approver`
   assumed HR was out of scope. HR sees every employee, so the scope check passes
   and the refusal is the manager-relationship check — a 403. The test now
   asserts that, which is the more meaningful claim.
3. **A test reached for `Session.object_session`** to insert a started request.
   Replaced with the existing `make_request` factory.

### Verification beyond the assertions

Six deliberate defects were injected into the workflow rules one at a time;
every one was caught:

| Injected defect | Result |
|---|---|
| Manager check disabled | caught |
| `status='PENDING'` condition removed from the UPDATE | caught |
| Cancellation's `not_before` condition removed | caught |
| Balance-room check on the UPDATE branch removed | caught |
| Balance-room check on the new-row branch removed | caught |
| Cancellation's start-date rule removed | caught |

The file was restored and verified byte-identical with `diff`.

---

## 4e. Stage 7: what was built

**Mostly verification, plus one real fix.** The concurrency mechanism already
existed (`BEGIN IMMEDIATE`, the conditional status flip, the conditional balance
update). Stage 7 exercised it with real threads and found that one failure path
was unhandled.

| Guarantee | Mechanism | Test |
|---|---|---|
| Two approvals of one request: one success, one 409 | conditional status UPDATE | `test_two_simultaneous_approvals_let_exactly_one_win` |
| Balance deducted exactly once | same | `test_two_simultaneous_approvals_deduct_once`, `..._four_simultaneous_...` |
| Approve vs reject: exactly one outcome | same | `test_approve_and_reject_racing_produce_one_outcome` |
| Two requests cannot jointly overdraw | conditional balance UPDATE | `test_competing_approvals_cannot_overdraw_the_balance` |
| Overlapping creates cannot both land | `BEGIN IMMEDIATE` serialises pre-checks | `test_overlapping_creates_cannot_both_succeed` |
| Duplicate emails cannot both land | same | `test_duplicate_email_creates_cannot_both_succeed` |
| Lock contention is retryable, not a 500 | **new** `OperationalError` handler → 503 | `test_lock_contention_is_a_retryable_503` |
| A retry after contention succeeds | — | `test_a_retry_after_contention_succeeds` |

### The defect found

A writer holding the SQLite lock past `busy_timeout` made `BEGIN IMMEDIATE`
raise `OperationalError: database is locked`, which escaped as an **unhandled
500**. Under load that is a plausible occurrence — it is precisely what the busy
timeout exists to bound — so a 500 misreports a transient, retryable condition.

Fixed by an `OperationalError` handler that maps **only** lock messages to
`503 DATABASE_BUSY` with `Retry-After: 1`. Any other `OperationalError` (a
missing table, a driver fault) is re-raised rather than masked, with a test that
pins that behaviour.

A last-resort `IntegrityError` → `409 CONSTRAINT_VIOLATION` handler was added
alongside it. No endpoint should reach it; it exists so a missed pre-check
surfaces as a client error rather than a 500 hiding an application bug.

### Verification beyond the assertions

- The concurrency suite was run **8 consecutive times**; all passed. Thread-based
  tests can pass once by luck, so repetition was part of the check, not an extra.
- Mutation check: removing the conditional balance room check was **caught**.
  Removing the conditional status check was **not** caught by the concurrency
  suite — because `BEGIN IMMEDIATE` serialises the requests anyway at
  `busy_timeout=5000`, so the two defensive layers overlap. The status check is
  still exercised deterministically by `test_transition_returns_false_on_a_second_call`
  (Stage 6). This is recorded as an honest gap rather than presented as two
  independent proofs.
- Both mutated files were restored and verified byte-identical with `md5sum`.

---

## 4f. Stage 8: what was built

The last mandatory feature from the original brief: a paginated, filtered list,
and a shared envelope on every list endpoint.

| Piece | Where | Behaviour |
|---|---|---|
| `Page[T]` envelope | `app/schemas.py` | `pages` derived in `Page.of`, so it cannot disagree with `total` |
| Paging parameters | `app/routers/_pagination.py` | one definition for all four lists; `page_size` capped at 100 |
| Count + slice | same | the count uses the *filtered* query, so `total` matches what was asked for |
| `GET /leave-requests` | `app/routers/leave_requests.py` | scoped, ordered by start date, then id |
| Filters | `app/services/request_filters.py` | date filter is **overlap**, inclusive both ends |

**A page past the end is `200` with an empty `items`**, not `404`. "You are past
the end" and "no such endpoint" should not look alike.

**`employee_id` narrows scope, never widens it.** The base query is already
limited to `visible_employee_ids`; the filter is ANDed on top. Asking for a
stranger's id gives an empty page, not their leave.

### Breaking change, as planned

The three Stage 4 lists moved from bare arrays to `Page[T]`. Five existing tests
asserted the old shape and were updated — no application regression, the change
itself. This was flagged in the Stage 4 plan as a deliberate breaking change
rather than an oversight.

### Verification beyond the assertions

Five deliberate defects were injected and every one was caught:

| Injected defect | Result |
|---|---|
| Offset ignores `page` | caught |
| Count ignores filters | caught |
| `pages` rounds down instead of up | caught |
| `from_date` compared to `start_date` (containment, not overlap) | caught |
| Status filter ignored | caught |

All three files were restored and verified byte-identical with `diff`.

---

## 5. Open issues still outstanding

Reported, **not fixed** — the human has not authorised changes.

### 🟠 1. The bare `pytest` command fails in this checkout

### 🟠 2. The bare `pytest` command fails in this checkout

`pytest.ini` sets no `pythonpath`, and the rootdir is not on `sys.path` here:

```
$ pytest       →  ModuleNotFoundError: No module named 'app'
$ python -m pytest  →  336 passed
```

The README now documents `python -m pytest` and explains why. Verified fix if
the short form is wanted: add `pythonpath = .` under `[pytest]`. Not applied —
`pytest.ini` is a configuration file.

### 🟡 3. Known limitations

| Item | Note |
|---|---|
| `total_working_days` vs sum of breakdown rows | Not DB-enforced; service is sole writer. Committing `total=99, sum=1` succeeds. |
| ~~Email uniqueness is case-sensitive~~ | **Resolved in Stage 4:** emails are lowercased on write and compared case-insensitively. |
| Manager cycles (A→B→A) accepted | Plan limitation; contractual, not enforced. A PATCH can create one. |
| Role is not checked against `manager_id` | An `employee`-role row can be a manager. Approval authority follows the link, not the role. |
| Datetimes are naive on read from SQLite | Values are UTC by construction; later logic must not assume `tzinfo`. |
| ~~`LeaveRequestUpdate` accepts an empty body~~ | **Resolved in Stage 5:** the PATCH handler calls `changes()`, which returns 400 `EMPTY_UPDATE`. |
| **No leave-request `GET`/list endpoint** | A created request can be read only from the create/PATCH response until Stage 8 adds listing. Deliberate: the plan puts listing with pagination. |
| **Overlap is calendar-based** | Two ranges sharing only a weekend conflict. Conservative and documented in `DESIGN.md`; not a defect. |
| `X-Employee-Id` shows as optional in OpenAPI | Declared `required=False` so a missing header reaches our handler and gets the documented 401, rather than FastAPI answering 422 `VALIDATION_ERROR` first (verified). The parameter description tells the reader it is required in practice. |
| **Mutation check not run on the Stage 4 delete guards** | The guard-removing edits were refused by the permission classifier. The guards have six tests; their non-vacuity is unproven by mutation. |
| **List endpoints return bare arrays** | Stage 8 changes these three shapes to `Page[T]`. A deliberate, documented breaking change, not an oversight. |
| **`LeaveTypeUpdate` with `name` set to its own value** | Handled: the duplicate check excludes the edited row. Same for holiday date and employee email. |

---

## 6. What Stage 9 is

From the approved plan, unchanged.

- Documentation polish: a consistency pass over the six documents so no claim
  contradicts the code, and the demo script is complete and ordered.
- No application code and no test changes — this is a documentation stage. If a
  document and the code disagree, the code wins and the document is corrected.

---

## 7. Awaiting

Human approval of the Stage 8 report. Open issue 1 (the bare `pytest` command) is
a configuration change that has not been made because `pytest.ini` is a config
file; `python -m pytest` is the documented form.
