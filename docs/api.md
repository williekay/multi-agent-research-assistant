# API: Multi-Agent Research Assistant

Base URL when serving locally: `http://127.0.0.1:8002`.
JSON in, JSON out. Errors are `{"error": {"code": "...", "message": "..."}}`
with the status from the typed error (400 validation, 404 not found,
409 conflict, 429 rate limited where applicable).

## Endpoints

- `GET /health`
- `GET /metrics`
- `POST /jobs`
- `GET /jobs?status=&q=&limit=&offset=`
- `GET /jobs/{id}`
- `POST /jobs/{id}/resume`
- `GET /jobs/{id}/report`
- `GET /search?q=`
- `POST /seed`

## Pagination

List endpoints accept `limit`/`offset` and return
`{"items": [...], "total": N, "limit": L, "offset": O, "has_more": bool}`.
Filters are query parameters documented per endpoint above.

## Example (real output, re-run 2026-12-29)

```text
crashed  [('plan','complete',1), ('research:1','complete',1), ('research:2','failed',1)]
complete [('plan',1), ('research:1',1), ('research:2',2), ('research:3',1), ('research:4',1), ('write',1)]
```

## Run it

```bash
PYTHONPATH=src python3 -m research_assistant serve --port 8002
# or: make serve   /   docker compose up --build
```
