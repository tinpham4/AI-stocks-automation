"""Create the login that may approve lessons. Safe to run again after a migration."""

import re
import secrets
import shutil
import subprocess
from pathlib import Path

from dotenv import dotenv_values
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]
CONTAINER = "stock-intelligence-postgres-1"
WRITES = ("lessons", "lesson_versions", "report_feedback")


def sql(role, password, database):
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", role) or not re.fullmatch(r"\w+", password):
        raise SystemExit("The reviewer name or password has unsupported characters.")
    grants = "\n".join(f"GRANT SELECT, INSERT ON {t} TO {role};" for t in WRITES)
    return f"""
    DO $$ BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='{role}') THEN
            CREATE ROLE {role} LOGIN;
        END IF;
    END $$;
    ALTER ROLE {role} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS
        PASSWORD '{password}';
    GRANT CONNECT ON DATABASE "{database}" TO {role};
    GRANT USAGE ON SCHEMA public TO {role};
    {grants}
    DROP POLICY IF EXISTS lesson_review ON lesson_versions;
    CREATE POLICY lesson_review ON lesson_versions FOR INSERT TO {role}
        WITH CHECK (changed_by = CURRENT_USER);
    """


def psql(admin, database, statements):
    # The password travels over standard input, never in process arguments.
    docker = shutil.which("docker") or str(Path.home() / ".docker/bin/docker")
    command = [docker, "exec", "-i", CONTAINER, "psql", "-qX", "-v", "ON_ERROR_STOP=1"]
    subprocess.run([*command, "-U", admin, "-d", database], input=statements, text=True, check=True)


def main():
    path = ROOT / ".env"
    config = dotenv_values(path)
    role = config.get("STOCK_DB_REVIEWER_USER") or "stock_reviewer"
    password = config.get("STOCK_DB_REVIEWER_PASSWORD") or ""
    new = {}
    if not password or password.startswith("change-me"):
        password = secrets.token_hex(24)
        reader = make_url(config["DATABASE_READER_URL"])
        new = {
            "STOCK_DB_REVIEWER_USER": role,
            "STOCK_DB_REVIEWER_PASSWORD": password,
            "DATABASE_REVIEWER_URL": reader.set(username=role, password=password).render_as_string(
                hide_password=False
            ),
        }
    database = config.get("STOCK_DB_NAME", "stock_market")
    psql(config.get("POSTGRES_ADMIN_USER", "postgres"), database, sql(role, password, database))
    if new:
        lines = [
            line for line in path.read_text().splitlines() if line.split("=")[0].strip() not in new
        ]
        path.write_text("\n".join([*lines, *(f"{k}={v}" for k, v in new.items())]) + "\n")
    print("Reviewer login ready. Restart make start so the dashboard can use it.")


if __name__ == "__main__":
    main()
