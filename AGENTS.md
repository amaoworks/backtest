# Repository Guidelines

## Project Structure

- `backend/src/backtest/` — FastAPI app (`api/`), dual backtest engines (`engine/nautilus`, `engine/reference`), built-in/rule/composite strategies (`strategies/`), market data & quote providers (`data/`: CSV, Futu WebAPI, Massive, Tiingo), result metrics/export (`results/`), SQLAlchemy + Alembic migrations (`db/`), and background job worker (`jobs/`).
- `frontend/src/` — React 19 + TypeScript + Vite workbench. App shell and global styles live in `app/`, typed API client and generated OpenAPI schema in `api/`, pure domain/form/chart/rule helpers in `lib/`, and UI components in `features/workbench/`. Static assets (including `sample-daily.csv`) live in `frontend/public/`.
- `backend/tests/` (`api/`, `data/`, `engine/`, `fixtures/`, `e2e_stack.py`) and `frontend/tests/` (`unit/`, `e2e/`) hold automated tests.
- `docs/` — engine parity rationale (`docs/adr/0001-engine-choice.md`), strategy & Rule/Composite JSON v1 specs (`docs/strategies.md`), data restore runbook (`docs/restore-data.md`), and the reference HTML prototype (`docs/prototype/backtest-workbench.html`). Deployment and runtime entrypoints live in `deploy/` (`Caddyfile`) and `scripts/`.

## Build and Development

Use Bash, `uv`, Node, and `pnpm` matching `.python-version` (Python 3.12) and `.nvmrc` (Node 24). Run all commands from the repository root:

- `./dev.sh` — installs locked dependencies and starts Vite (`127.0.0.1:4173`), FastAPI (`127.0.0.1:8000`, Swagger at `/api/docs`), and the worker. Uses ephemeral mock YPASS login when `OIDC_ISSUER` is unset, or real OIDC (persisting under `./data.local`) when configured in `.env`. Pass `--skip-install`, `--port`, `--api-port`, or `--env-file` as needed.
- `./dev.sh docker` / `./dev.sh build` / `./dev.sh down` — runs or builds the unified single-container stack (Caddy + API + worker on `127.0.0.1:8080`, mounting `./data:/data`). Note: Futu uses signed REST WebAPI; legacy OpenD is removed.
- `pnpm --dir frontend build` — runs `tsc --noEmit` and builds the production frontend bundle.
- `pnpm --dir frontend openapi:generate` — regenerates `frontend/src/api/schema.d.ts` from `backtest.api.openapi`. Never hand-edit `schema.d.ts`; regenerate and commit its diff whenever API schemas or strategy parameters change (CI enforces `git diff --exit-code`).

## Architecture & Domain Invariants

- **Dual-engine parity**: `ENGINE=nautilus` (default, NautilusTrader) and `ENGINE=reference` (pure-Python reference; also automatic fallback when Nautilus share limits are exceeded) share strategy signals and ledger accounting (`docs/adr/0001-engine-choice.md`). Changes to execution, fees/slippage, short/margin accounting, or strategies must behave identically across both engines and preserve prototype golden parity (`G01`–`G16`).
- **Strategy registration**: Built-in strategies declare Pydantic `Parameters` and `StrategyConfig` models in `backend/src/backtest/strategies/` and register `DEFINITION` in `strategies/registry.py`. The registry drives API request unions, `GET /api/strategies` JSON Schemas, and auto-rendered frontend parameter forms. Follow `docs/strategies.md` for `rule_builder` and `composite` JSON v1 contracts.
- **Database migrations**: Update models in `backend/src/backtest/db/models.py` and add sequential numbered Alembic scripts in `backend/src/backtest/db/migrations/versions/` (`000N_<name>.py`; applied automatically on startup via `upgrade_database`). Use `op.batch_alter_table(...)` so migrations stay SQLite-compatible.

## Coding Style & Localization

- **Python**: 4-space indentation, `snake_case` modules/functions. Pyright runs in `standard` mode globally and **`strict` mode** on `backtest.engine`, `backtest.results`, and `backtest.data`. Ruff enforces `E4`, `E7`, `E9`, `F`, `I`, and `UP`.
- **TypeScript / React**: 2-space indentation, `PascalCase` React components. Keep pure calculations/state transforms in `frontend/src/lib/` (covered by unit tests) rather than inside large JSX components.
- **Language convention**: Write code identifiers, comments, and commit messages in **English**. Write user-facing UI copy, strategy titles/descriptions, and API validation/error messages in **Simplified Chinese** (`简体中文`) to match the workbench.

## Verification & Testing

Run the same checks enforced by `.github/workflows/ci.yml` from the repository root:

- **Backend lint, format & types**:
  - `uv run --locked --project backend ruff check backend`
  - `uv run --locked --project backend ruff format --check backend`
  - `uv run --locked --project backend pyright --project backend`
- **Backend tests & coverage** (`test_*.py`, CI requires >= 90% combined coverage across `backtest.engine` and `backtest.results`):
  - `uv run --locked --project backend pytest backend/tests --cov=backtest.engine --cov=backtest.results --cov-fail-under=90`
- **Prototype golden fixtures**:
  - `node scripts/extract-prototype-golden.mjs --check` (run without `--check` only when intentionally refreshing fixtures from `docs/prototype/backtest-workbench.html`).
- **Frontend lint, format, unit & E2E tests**:
  - `pnpm --dir frontend lint` and `pnpm --dir frontend format:check`
  - `pnpm --dir frontend test` (Vitest `frontend/tests/unit/**/*.test.ts`)
  - `pnpm --dir frontend test:e2e` (Playwright `frontend/tests/e2e/*.spec.ts`; install browser once via `pnpm --dir frontend exec playwright install chromium`). Playwright launches its own backend on `:8000` and preview server on `:4173` with `reuseExistingServer: false`—stop `./dev.sh` first to avoid port conflicts.

## Commits, Releases & Configuration

- **Commits & PRs**: Use Conventional Commits (e.g., `feat(strategy): ...`, `fix(engine): ...`, `feat(deploy)!: ...`). In PRs, summarize behavioral changes and verification checks run, link issues when applicable, and attach screenshots for visible workbench UI changes.
- **Versioning & releases**: Keep `backend/pyproject.toml`, `backend/src/backtest/config.py` (`app_version`), and `frontend/package.json` on the same SemVer string. GHCR images publish only when a `vX.Y.Z` GitHub Release is published (`.github/workflows/release.yml`).
- **Secrets & local data**: Copy `.env.example` to `.env` (`chmod 600 .env`) for local settings. Never commit `.env*` (except `.env.example`), PEM private keys, OIDC/quote API credentials, or runtime data directories (`./data`, `./data.local`).
