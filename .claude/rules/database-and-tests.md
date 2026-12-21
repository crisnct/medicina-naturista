---
paths:
  - "src/backend/migrations/**"
  - "src/scripts/migrate_database.py"
  - "src/tests/**"
---

# Migrations and tests

- All pending migrations run in one transaction: each file drops its own temporary tables.
- A migration that changes the product or condition catalog makes the rankings and the safety lists stale: tell the user.
- Change and run existing tests only; do not add test files or cases.
- Integration tests rewrite the schema. Use a throwaway database (`createdb -T template0 …`) through
  `TEST_POSTGRES_URL` and drop it afterwards; never the application's database.
- Scripts outside the web app need `configure_settings(Settings.from_env(dotenv=True))`, otherwise they connect to
  the default port and time out.
