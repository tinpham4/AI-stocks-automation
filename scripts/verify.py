"""Run a complete migration cycle and tests against a fresh, disposable local DB."""

import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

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


def run(*cmd):
    subprocess.run(cmd, env=env, check=True)


db = [docker, "exec", "stock-intelligence-postgres-1"]
python = [sys.executable, "-m"]
run(*db, "createdb", "-U", admin, "-O", owner.username, name)
try:
    run(*python, "alembic", "upgrade", "head")
    run(*python, "alembic", "check")
    run(*python, "pytest")
    run(*python, "alembic", "downgrade", "base")
finally:
    run(*db, "dropdb", "-U", admin, name)
