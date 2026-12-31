# Local runtime

## Requirements

- Docker Engine and Docker Compose v2.
- A local `.env` file created from `.env.example`.

## Start

1. Copy `.env.example` to `.env`.
2. Set a strong, unique `POSTGRES_PASSWORD` in `.env`.
3. Run `docker compose up --build -d`.
4. Check `docker compose ps` and `docker compose logs api db`.
5. Verify `http://localhost:8000/health` and `http://localhost:8000/docs`.

## Tests without Docker

From the repository root, create a Python 3.12 virtual environment, install `backend/requirements.txt`, then run `python -m pytest`.

## Database initialization

The SQL file is mounted into PostgreSQL's initialization directory and runs only when the data volume is first created. The `vector` extension must be available in the selected pgvector image. Existing volumes are not automatically migrated; apply later schema changes through explicit migrations.

## Stop

Run `docker compose down`. This preserves the database volume. `docker compose down -v` deletes persisted database data and must not be used unless data destruction is explicitly intended.
