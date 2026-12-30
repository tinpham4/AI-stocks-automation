"""Run a complete migration cycle and tests against a fresh, disposable local DB."""

import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

from create_reviewer import psql, sql
from dotenv import dotenv_values
from sqlalchemy.engine import make_url

config = dotenv_values(".env")
docker = shutil.which("docker") or str(Path.home() / ".docker/bin/docker")
name = "stock_test_" + uuid.uuid4().hex
admin = config.get("POSTGRES_ADMIN_USER", "postgres")
owner = make_url(config["DATABASE_OWNER_URL"])
if owner.host not in {"localhost", "127.0.0.1"}:
    raise SystemExit("Only local Docker databases are supported.")
url = owner.set(database=name).render_as_string(hide_password=False)
env = dict(
    os.environ,
    PYTHONPATH="src",
    DATABASE_OWNER_URL=url,
    DATABASE_URL=url,
    TEST_DATABASE_URL=url,
    DATABASE_READER_URL=url,
)
# Permission tests sign in as the real roles, plus a reviewer that exists only for this run.
reviewer = "test_reviewer_" + uuid.uuid4().hex[:12]
secret = uuid.uuid4().hex
for key, source in [("INGEST", "DATABASE_URL"), ("READER", "DATABASE_READER_URL")]:
    env[f"TEST_{key}_URL"] = (
        make_url(config[source]).set(database=name).render_as_string(hide_password=False)
    )
env["TEST_REVIEWER_URL"] = owner.set(
    database=name, username=reviewer, password=secret
).render_as_string(hide_password=False)


def run(*cmd):
    subprocess.run(cmd, env=env, check=True)


db = [docker, "exec", "stock-intelligence-postgres-1"]
python = [sys.executable, "-m"]
run(*db, "createdb", "-U", admin, "-O", owner.username, name)
try:
    # The same default rights that docker/postgres/init gives the live database.
    ingest, reader = (make_url(config[k]).username for k in ("DATABASE_URL", "DATABASE_READER_URL"))
    default = f'ALTER DEFAULT PRIVILEGES FOR ROLE "{owner.username}" IN SCHEMA public GRANT'
    psql(
        admin,
        name,
        f'{default} SELECT, INSERT, UPDATE ON TABLES TO "{ingest}";'
        f'{default} SELECT ON TABLES TO "{reader}";',
    )
    run(*python, "alembic", "upgrade", "head")
    run(*python, "alembic", "check")
    psql(admin, name, sql(reviewer, secret, name))
    run(*python, "pytest")
    run(*python, "alembic", "downgrade", "base")
finally:
    run(*db, "dropdb", "-U", admin, name)
    psql(admin, "postgres", f"DROP ROLE IF EXISTS {reviewer};")
