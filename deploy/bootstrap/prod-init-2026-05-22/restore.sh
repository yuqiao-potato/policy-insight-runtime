#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
PACKAGE_DIR="$ROOT_DIR/deploy/bootstrap/prod-init-2026-05-22"
MANIFEST_PATH="$PACKAGE_DIR/manifest.json"
export PYTHONPATH="$ROOT_DIR/src${PYTHONPATH:+:$PYTHONPATH}"

if [[ -z "${PI_DATABASE_URL:-}" ]]; then
  echo "PI_DATABASE_URL is required" >&2
  exit 1
fi

if ! command -v psql >/dev/null 2>&1; then
  echo "psql is required" >&2
  exit 1
fi

if ! command -v pg_restore >/dev/null 2>&1; then
  echo "pg_restore is required" >&2
  exit 1
fi

if [[ -x "$ROOT_DIR/.venv/bin/python" ]]; then
  PYTHON_BIN="$ROOT_DIR/.venv/bin/python"
else
  PYTHON_BIN="$(command -v python3)"
fi

if [[ ! -f "$MANIFEST_PATH" ]]; then
  echo "manifest file not found: $MANIFEST_PATH" >&2
  exit 1
fi

CURRENT_COMMIT="$(git -C "$ROOT_DIR" rev-parse HEAD)"
MANIFEST_VALUES="$(
  MANIFEST_PATH="$MANIFEST_PATH" "$PYTHON_BIN" -c '
import json
import os
from pathlib import Path

manifest = json.loads(Path(os.environ["MANIFEST_PATH"]).read_text(encoding="utf-8"))
print(manifest["git_commit"])
print(manifest["dump_file"])
'
)"
MANIFEST_COMMIT="$(printf '%s\n' "$MANIFEST_VALUES" | sed -n '1p')"
DUMP_FILE="$(printf '%s\n' "$MANIFEST_VALUES" | sed -n '2p')"
DUMP_PATH="$PACKAGE_DIR/$DUMP_FILE"

if [[ ! -f "$DUMP_PATH" ]]; then
  echo "dump file not found: $DUMP_PATH" >&2
  exit 1
fi

if [[ -x "$ROOT_DIR/.venv/bin/alembic" ]]; then
  ALEMBIC_BIN="$ROOT_DIR/.venv/bin/alembic"
else
  ALEMBIC_BIN="$(command -v alembic)"
fi

ALEMBIC_DATABASE_URL="$(
  PI_DATABASE_URL="$PI_DATABASE_URL" "$PYTHON_BIN" -c '
import os
from policy_runtime.infrastructure.db.session import _resolve_database_url

print(_resolve_database_url(os.environ["PI_DATABASE_URL"]))
'
)"
ALEMBIC_CONFIG_PATH="$(mktemp "${TMPDIR:-/tmp}/prod-init-alembic.XXXXXX.ini")"
trap 'rm -f "$ALEMBIC_CONFIG_PATH"' EXIT

ROOT_DIR="$ROOT_DIR" ALEMBIC_CONFIG_PATH="$ALEMBIC_CONFIG_PATH" ALEMBIC_DATABASE_URL="$ALEMBIC_DATABASE_URL" "$PYTHON_BIN" -c '
import configparser
import os
from pathlib import Path

config_path = Path(os.environ["ROOT_DIR"]) / "alembic.ini"
config = configparser.RawConfigParser()
config.optionxform = str
config.read(config_path, encoding="utf-8")
config.set("alembic", "sqlalchemy.url", os.environ["ALEMBIC_DATABASE_URL"])
with Path(os.environ["ALEMBIC_CONFIG_PATH"]).open("w", encoding="utf-8") as handle:
    config.write(handle)
'

if [[ "$CURRENT_COMMIT" != "$MANIFEST_COMMIT" ]]; then
  echo "warning: current HEAD $CURRENT_COMMIT does not match manifest git_commit $MANIFEST_COMMIT" >&2
fi

"$PYTHON_BIN" -m policy_runtime.app.cli prod-init-check-empty --database-url "$PI_DATABASE_URL"

# PG18 client tools can emit statements that PG16 rejects during restore.
# Filter only the known incompatible/session-setup lines before piping into psql.
pg_restore \
  --file=- \
  --no-owner \
  --no-privileges \
  "$DUMP_PATH" \
  | sed \
      -e '/^SET transaction_timeout = 0;$/d' \
      -e '/^CREATE SCHEMA public;$/d' \
      -e "/^COMMENT ON SCHEMA public IS 'standard public schema';$/d" \
  | psql "$PI_DATABASE_URL" -v ON_ERROR_STOP=1 -1

(
  cd "$ROOT_DIR"
  PI_DATABASE_URL="$PI_DATABASE_URL" "$ALEMBIC_BIN" -c "$ALEMBIC_CONFIG_PATH" upgrade head
)

"$PYTHON_BIN" -m policy_runtime.app.cli prod-init-verify --database-url "$PI_DATABASE_URL"
