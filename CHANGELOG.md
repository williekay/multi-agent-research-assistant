# Changelog

All notable changes to this project are recorded here. Dates are the day the
change landed in this repo.

## Unreleased

- Layered service/API: job registry in SQLite (`storage.py`), `service.py`
  (create/list/filter/resume/report/search/metrics), `api.py` (stdlib HTTP
  JSON API), `config.py`, typed `errors.py`, structured JSON logging.
- New CLI subcommands: `serve`, `jobs`, `seed`.
- Dockerfile, docker-compose, Makefile, `.env.example`, architecture/API docs.

## 0.1.0

- Initial release: core engine, CLI, demo, tests and CI.
