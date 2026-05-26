# Runtime Prod Init Bootstrap Package

This package restores the one-time production initialization snapshot into an empty target database.

## Restore

```bash
export PI_DATABASE_URL="postgresql://user:pass@host:5432/dbname"
bash deploy/bootstrap/prod-init-2026-05-22/restore.sh
```

## Notes

- The target database must be empty before running the restore.
- The restore script checks for `psql`, `pg_restore`, the package manifest, and the dump file before starting.
- Restore streams `pg_restore` output through a small compatibility filter before piping it into `psql` in a single transaction.
- After restore, the script runs `alembic upgrade head` and `prod-init-verify`.
