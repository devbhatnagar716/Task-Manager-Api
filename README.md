# Natural-Language Task API

A Django REST Framework API where you can type a task in plain English
(*"Remind me to pay rent on the 1st of every month"*) and get a structured task back.
It supports subtasks, idempotent retries, validation with one consistent error shape,
filtering / search / ordering / pagination, and OpenAPI docs (`openapi.yaml`).

The natural-language step sits behind `parse_task_text(text, today)` in `tasks/ai.py`.
It is rule-based now and can be swapped for an LLM later.

## Setup

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt

docker run --name tasks-pg -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=tasks_db \
  -p 5432:5432 -d postgres:16

python manage.py migrate
python manage.py runserver
python manage.py test                # 12 tests (set USE_SQLITE=1 to skip Postgres)
```

DB settings come from env vars (defaults in `.env.example`). Optional LLM key:
`export LLM_API_KEY=...` (read with `os.environ.get` in `settings.py`; if an LLM
wrapper is added and the key is missing it must return **503** in the error shape).
`.env` is git-ignored.

## Error shape (every 4xx/5xx)

```json
{ "error": { "code": "VALIDATION_ERROR", "message": "Validation failed",
             "details": [{ "field": "title", "issue": "must not be empty" }] } }
```

| Status | code | When |
|---|---|---|
| 400 | `VALIDATION_ERROR` / `INVALID_OPERATION` | bad input; subtask of a subtask |
| 404 | `NOT_FOUND` | unknown id / page |
| 422 | `IDEMPOTENCY_KEY_REUSED` | same key, different body |
| 502 | `PARSER_ERROR` / `AI_OUTPUT_INVALID` | parser raised or returned invalid data (nothing saved) |
| 503 | (reserved) | LLM key missing |

## Endpoints

### Task fields
`title` (req), `description` (req), `completed` (bool, default false), `due_date` (`YYYY-MM-DD`, optional),
`priority` (`low|medium|high`, default medium), `parent` (task id, optional), `created_at`, `updated_at`.

### `POST /api/tasks/` → 201  (supports `Idempotency-Key`)
```bash
curl -X POST localhost:8000/api/tasks/ -H 'Content-Type: application/json' \
  -d '{"title":"Pay rent","description":"Monthly rent","due_date":"2026-12-01","priority":"high"}'
```
```json
{"id":1,"title":"Pay rent","description":"Monthly rent","completed":false,"due_date":"2026-12-01",
 "priority":"high","parent":null,"created_at":"...","updated_at":"..."}
```
**Validation error** (`{"title":"","description":"x","due_date":"2026-02-30"}`) → 400
```json
{"error":{"code":"VALIDATION_ERROR","message":"Validation failed","details":[
  {"field":"title","issue":"must not be empty"},
  {"field":"due_date","issue":"Date has wrong format. Use one of these formats instead: YYYY-MM-DD."}]}}
```

### `GET /api/tasks/` · `GET|PUT|PATCH|DELETE /api/tasks/{id}/`
List (paginated, 10/page), retrieve, update, delete (204; also deletes subtasks).

### `POST /api/tasks/from-text/` → 201  (supports `Idempotency-Key`)
```bash
curl -X POST localhost:8000/api/tasks/from-text/ -H 'Content-Type: application/json' \
  -d '{"text":"Remind me to pay rent on the 1st of every month"}'
```
```json
{"id":2,"title":"Pay rent","description":"Remind me to pay rent on the 1st of every month",
 "completed":false,"due_date":"2026-12-01","priority":"medium","parent":null,
 "created_at":"...","updated_at":"...","recurrence":"monthly"}
```
Parser output is passed through `TaskSerializer` like user input; failure → **502**, nothing saved.

**Parser contract** (swap for an LLM with the same signature):
```python
def parse_task_text(text: str, today: datetime.date) -> dict:
    # {"title": str, "description": str, "due_date": "YYYY-MM-DD" | None,
    #  "recurrence": "daily"|"weekly"|"monthly"|"yearly" | None}
```

### Subtasks
- `POST /api/tasks/{id}/subtasks/` → 201 (400 if `{id}` is itself a subtask)
- `GET /api/tasks/{id}/subtasks/` → 200 list
- `POST /api/tasks/{id}/breakdown/` → 201 list (supports `Idempotency-Key`). Uses
  `break_down_task(task) -> list[dict]`: splits the title on "and"/commas, else a plan/do/review
  template. Every item is validated first; if any fails, **none** are saved (502).

### Idempotency
Send `Idempotency-Key: <string>` on `POST /api/tasks/`, `/from-text/`, `/{id}/breakdown/`.
Same key + same body → stored response replayed (no new rows, parser not called again).
Same key + different body → 422. Only 2xx responses are stored. (In-memory: resets on restart.)

### Filtering, search, ordering, pagination
| Feature | Example |
|---|---|
| Pagination (10/page) | `GET /api/tasks/?page=2` |
| Filter | `?completed=true`, `?priority=high` |
| Search title+description | `?search=rent` |
| Ordering | `?ordering=-created_at` (also `due_date`, `priority`, `title`, `updated_at`) |
| Priority endpoint | `GET /api/tasks/priority/{low|medium|high}/` (400 otherwise) |
| Combined | `GET /api/tasks/?completed=false&priority=high&search=rent&ordering=-created_at&page=1` |

## What the AI-generated checklist missed (and what I changed)
> TODO (write this yourself after Step 8): list the cases the AI checklist missed and what you added.
> Candidates covered by `tasks/tests.py`: impossible dates, non-boolean `completed`, non-numeric ids,
> repeated key with different body, failed request not cached, parser returning empty title / wrong types,
> subtask of a subtask, partial breakdown failure saving nothing, out-of-range page, bad filter values.
