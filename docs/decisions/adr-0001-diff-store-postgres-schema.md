---
status: "proposed"
date: 2026-12-05
decision-makers: Adaptive UI team
consulted:
informed: Adaptive UI team
---

# Store UI diffs as a versioned chain in PostgreSQL

## Context and Problem Statement

The adaptive UI service turns a user's request into a UI diff (`schemas/diff.json`).
Rollback (T3.4) and the audit trail (T3.5) need those diffs stored durably, scoped to
one OpenProject user and one project, with a history that can be walked back. Until
now the service kept everything in memory. Which store and schema should hold the
history, and which rules must the database itself enforce?

## Decision Drivers

- Each user and project must have exactly one active version at a time, even when
  requests run concurrently.
- Rollback walks from a version to its parent, so the chain must never cross into
  another user's or project's history.
- Diff payloads follow a JSON schema that will keep changing.
- The service is async (FastAPI), so database access must not block the event loop.
- All three team machines and CI must reproduce the same database from a fresh clone.

## Considered Options

- PostgreSQL with SQLAlchemy 2.0 (async, asyncpg) and Alembic migrations
- SQLite file database
- A document store (for example, MongoDB)

## Decision Outcome

Chosen option: "PostgreSQL with SQLAlchemy 2.0 (async, asyncpg) and Alembic", because
it is the only option that enforces the invariants below in the database (partial
unique indexes, composite foreign keys, `JSONB` checks). OpenProject already runs on
PostgreSQL, so the team operates one database technology.

### Schema

| Table | Columns | Notes |
| --- | --- | --- |
| `versions` | `version_id` UUID PK, `parent_id` UUID, `user_id` BIGINT, `project_id` BIGINT, `is_active` BOOL, `created_at` TIMESTAMPTZ | One node of a user's history in one project |
| `diffs` | `diff_id` UUID PK, `version_id` UUID FK, `payload` JSONB, `created_at` TIMESTAMPTZ | The diff(s) that produced a version |
| `audit_log` | `audit_id` BIGINT identity PK, `user_id`, `project_id`, `action` VARCHAR(64), `version_id` UUID FK (nullable), `timestamp` TIMESTAMPTZ | Append-only record of what happened; `version_id` is empty for actions that create no version, such as a rejection |

`user_id` and `project_id` are OpenProject IDs. They are not foreign keys, because
OpenProject owns those records in its own database. `project_id` is required: a
version always belongs to a project.

### Invariants enforced by the database

1. **One active version per user and project.** The partial unique index
   `uq_versions_one_active_per_scope` on `(user_id, project_id) WHERE is_active`
   rejects a second active row. It permits zero active versions (before a user's first
   change), so "exactly one" holds from the first activation on.
2. **The version chain stays inside its scope.** The composite foreign key
   `fk_versions_parent_same_scope` maps `(parent_id, user_id, project_id)` to
   `versions(version_id, user_id, project_id)`, so a parent must belong to the same
   user and project. `parent_id` is `NULL` only for the first version of a chain.
   `ck_versions_not_own_parent` blocks a version from being its own parent.
3. **History is not deleted.** Foreign keys from `diffs`, `audit_log` and child
   versions use `ON DELETE RESTRICT`.
4. **Payloads are JSON objects.** `ck_diffs_payload_is_object` rejects arrays and
   scalars. Validation against `schemas/diff.json` stays in the service, so the schema
   can change without a migration.

### Rule for code that changes the active version

The unique index is not deferrable. Activating a version must therefore run in one
transaction, in this order:

1. Set `is_active = false` on the current active version for the user and project.
2. Set `is_active = true` on the target version (new or older, for rollback).
3. Write the `audit_log` row.

Two concurrent requests for the same scope cannot both succeed: the second fails with
an `IntegrityError` on `uq_versions_one_active_per_scope` and should be retried or
reported. A rollback activates an existing older version. It does not delete or
rewrite newer versions, so the history stays complete.

### Confirmation

- `adaptive_ui_service/tests/test_db_schema.py` runs against a PostgreSQL service
  container in CI (`.github/workflows/ci.yml`). It covers each invariant above,
  checks that the ORM models match the migrations (`compare_metadata`), and runs
  downgrade then upgrade twice to show that migrations can be reapplied.
- `alembic -c adaptive_ui_service/alembic.ini check` reports no difference between the
  models and the migrated schema.

## Pros and Cons of the Options

### PostgreSQL with SQLAlchemy 2.0 (async) and Alembic

- Good, because partial unique indexes and composite foreign keys enforce the
  invariants under concurrency, not only in application code.
- Good, because `JSONB` stores diffs as-is and can be queried and indexed later.
- Good, because the team already runs PostgreSQL for OpenProject.
- Good, because Alembic gives versioned, reversible migrations.
- Neutral, because local development needs Docker (`adaptive_ui_service/docker-compose.yml`).
- Bad, because it adds three dependencies (SQLAlchemy, asyncpg, Alembic).

### SQLite file database

- Good, because it needs no server.
- Bad, because concurrent writers serialize on one lock, and there is no native async
  driver of the same maturity.
- Bad, because its JSON support is weaker, and tests on SQLite would not match
  production behaviour.

### Document store

- Good, because it fits the JSON payloads naturally.
- Bad, because it cannot enforce "one active version per scope" or the same-scope
  parent rule without application-level locking.
- Bad, because it adds a technology nobody on the team runs yet.

## More Information

- Issue: T3.3 (#39). Builds on T3.1 (diff schema) and is used by T3.4 (rollback) and
  T3.5 (audit trail).
- Revisit if diffs need cross-project sharing, or if history must be pruned for size.
