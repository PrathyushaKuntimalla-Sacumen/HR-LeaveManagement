# LeaveFlow — Claude Code Usage

This document explains how Claude Code was used during the development of LeaveFlow, what work was delegated to it, what decisions and corrections were made by the human, and how the generated implementation was verified.

## 1. Development Approach

The project was developed incrementally in eight implementation stages.

Before implementation started:
- The complete problem statement and acceptance criteria were provided.
- A written implementation plan was requested from Claude Code.
- The plan was revised through two rounds of human feedback.
- Implementation started only after the human approved the plan.

Each stage was implemented and tested separately to keep changes reviewable and reduce the risk of breaking previously completed functionality.

Claude Code was used as the primary implementation and testing assistant. The human remained responsible for requirements, architectural decisions, scope, reviewing implementation reports, and approving subsequent work.

## 2. What Was Delegated to Claude Code

Claude Code was responsible for the following work:

### Project Setup
- Creating the initial project structure.
- Configuring FastAPI, SQLAlchemy, SQLite, and Pydantic.
- Setting up application configuration and database sessions.
- Implementing application error handling and the app factory.
- Configuring the test environment and dependencies.

### Application Development

Claude Code implemented the application across eight stages:

| Stage | Work delegated |
|---|---|
| 1 | Project scaffolding, database configuration, error handling, and application factory |
| 2 | SQLAlchemy models, Pydantic schemas, database constraints, and seed script |
| 3 | Identity resolution, role-based authorization, and employee relationship checks |
| 4 | Employee, leave type, holiday, and balance endpoints |
| 5 | Working-day calculations, leave request creation, and updates |
| 6 | Approval, rejection, cancellation, and balance deduction |
| 7 | Concurrency handling and database error mapping |
| 8 | Pagination, filtering, and date-window queries |

### Testing and Documentation

Claude Code also:
- Created the automated test suite.
- Added positive and negative test cases.
- Tested authorization and business rules.
- Performed concurrency testing using real threads.
- Used mutation testing to check whether important tests detected deliberately introduced defects.
- Created and updated the README, design note, demo guide, and this usage document.

## 3. What the Human Contributed

The human was responsible for defining requirements and making important design decisions.

Examples include:

- Defining employee, manager, and HR permissions.
- Deciding that leave requests should be cancelled rather than physically deleted.
- Restricting approval and rejection to the employee's direct manager, excluding HR.
- Requiring employees to have an assigned manager before filing leave.
- Deciding that leave balances should be deducted only after approval.
- Requiring balance validation during both request creation and approval.
- Defining cross-year leave calculations and per-year balance deductions.
- Requiring atomic workflow transitions and concurrency protection.
- Defining pagination and filtering requirements.
- Reviewing implementation plans and providing feedback before approving work.

The human also specified that each stage should preserve previously implemented functionality and that the complete test suite should be executed after changes.

## 4. Errors Found and Corrections Made

Claude Code was not treated as infallible. Its implementation and tests were checked through test execution, manual probing, and review.

Some important examples:

### 1. Transaction Handling

The initial transaction helper started `BEGIN IMMEDIATE` unconditionally.

A manual check revealed that an already-active SQLAlchemy transaction could cause SQLite to raise:

`cannot start a transaction within a transaction`

Claude Code corrected the transaction helper to handle existing implicit transactions and added regression tests.

### 2. Identity Validation

The initial employee identity implementation did not handle extremely large numeric IDs safely.

Testing with a 30-digit employee ID produced an `OverflowError` from SQLite.

Further testing also exposed an issue with extremely long numeric headers and Python's integer conversion limit.

The implementation was corrected to validate ASCII digits, enforce SQLite's integer range, and handle leading zeros safely.

### 3. Leave Request Updates

Updating an existing request's yearly breakdown initially caused a database constraint violation.

The problem occurred because SQLAlchemy attempted to insert a new yearly breakdown row before deleting the existing row with the same unique key.

The implementation was corrected to update existing breakdown rows in place.

### 4. Concurrency Handling

Testing database lock contention revealed that an `OperationalError` could escape as an HTTP 500.

Claude Code corrected the error handling to return:

- HTTP 503
- `DATABASE_BUSY`
- `Retry-After: 1`

Other operational database errors continue to be raised rather than incorrectly classified as lock contention.

### 5. Test Quality

During development, some tests were found to be too weak or based on incorrect assumptions.

Examples included:
- Constraint tests checking only for a generic `IntegrityError` rather than the specific constraint.
- Incorrect test fixtures that did not satisfy the manager requirement.
- Test scenarios that failed during request creation instead of reaching the intended approval-time validation.

These were corrected, and additional tests were added to cover the intended behavior.

## 5. How the Implementation Was Verified

The project was verified through several testing approaches.

| Verification method | Purpose |
|---|---|
| Automated tests | Verify API behavior, schemas, models, and business rules |
| Negative testing | Verify invalid requests and unauthorized operations |
| Manual probing | Discover edge cases not covered by existing tests |
| Mutation testing | Verify that important tests detect deliberately introduced defects |
| Concurrency testing | Verify simultaneous approval and database lock handling |
| Regression testing | Ensure previously implemented functionality continues working |

Mutation testing was performed at several stages by temporarily introducing defects and checking whether the test suite detected them.

One important limitation was identified: the concurrency tests do not independently prove the necessity of both `BEGIN IMMEDIATE` and the conditional status update because the transaction lock already serializes competing writers. This limitation was documented rather than claiming stronger test coverage than was demonstrated.

## 6. Test Results

The current automated test suite contains **336 tests**, all passing.

All 336 tests were written by Claude Code. The human provided the acceptance criteria and reviewed the reported test results but did not independently author or audit every test.

The tests cover:

- Database models and constraints.
- Pydantic validation.
- Identity and authorization.
- Employee and leave type management.
- Holiday and balance endpoints.
- Leave request creation and updates.
- Working-day calculations.
- Approval, rejection, and cancellation.
- Transaction rollback.
- Concurrent approvals and database lock handling.
- Pagination and filtering.

The test suite uses separate temporary, file-backed SQLite databases to avoid modifying the application's default database.

## 7. Limitations and Lessons Learned

Claude Code accelerated implementation, test creation, debugging, and documentation. However, generated code and test results still required verification.

Important lessons from this process:

- A passing test suite does not automatically prove that every important scenario is covered.
- Requirements and acceptance criteria should be clear before implementation.
- Architectural decisions should be reviewed before allowing implementation to proceed.
- Manual probing helps identify edge cases that ordinary tests may miss.
- Mutation testing can help identify tests that pass without actually verifying the intended behavior.
- Generated code should not be accepted without understanding its behavior and trade-offs.

The application implementation and automated tests were generated by Claude Code. No manually authored application code is claimed. Human contributions focused on requirements, design decisions, review, corrections to the implementation plan, and verification of reported results.

## Conclusion

Claude Code was used as the primary coding and testing assistant, but the development process remained guided by human-defined requirements and architectural decisions.

The main objective was not simply to generate working code, but to build the application incrementally, verify its behavior, identify implementation defects, and document the decisions and limitations honestly.