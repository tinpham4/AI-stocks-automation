"""Install the project's named workflows and a dedicated encrypted n8n credential."""

import argparse
import json
import secrets
import shutil
import subprocess
import uuid
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
JOBS = {
    "prices": "0 10 18 * * 1-5",
    "filings": "0 30 17 * * 1-5",
    "news": "0 0 18 * * 1-5",
    "reports": "0 20 18 * * 1-5",
    "learning": "0 30 18 * * 1-5",
}
CREDENTIAL = "stocksLocalKey01"
CONTAINER = "stock-intelligence-n8n-1"


def workflow(job, cron):
    trigger = {
        "parameters": {"rule": {"interval": [{"field": "cronExpression", "expression": cron}]}},
        "id": str(uuid.uuid5(uuid.NAMESPACE_URL, "stock-intel/cron/" + job)),
        "name": "Weekday schedule",
        "type": "n8n-nodes-base.scheduleTrigger",
        "typeVersion": 1.2,
        "position": [0, 0],
    }
    request = {
        "parameters": {
            "method": "POST",
            "url": "http://host.docker.internal:8765/jobs/" + job,
            "authentication": "genericCredentialType",
            "genericAuthType": "httpHeaderAuth",
            "options": {"timeout": 600000},
        },
        "credentials": {"httpHeaderAuth": {"id": CREDENTIAL, "name": "Stock intelligence runner"}},
        "id": str(uuid.uuid5(uuid.NAMESPACE_URL, "stock-intel/request/" + job)),
        "name": "Run " + job,
        "type": "n8n-nodes-base.httpRequest",
        "typeVersion": 4.2,
        "position": [260, 0],
    }
    manual = {
        "parameters": {},
        "type": "n8n-nodes-base.executeWorkflowTrigger",
        "typeVersion": 1,
        "position": [0, 180],
        "name": "On demand",
        "id": str(uuid.uuid5(uuid.NAMESPACE_URL, "stock-intel/manual/" + job)),
    }
    return {
        "id": "StockIntel" + job.title(),
        "name": "Stock intelligence · " + job,
        "active": True,
        "nodes": [trigger, manual, request],
        "connections": {
            name: {"main": [[{"node": "Run " + job, "type": "main", "index": 0}]]}
            for name in ["Weekday schedule", "On demand"]
        },
        "settings": {"timezone": "America/Chicago", "executionOrder": "v1"},
    }


def docker(*args, data=None):
    binary = shutil.which("docker") or str(Path.home() / ".docker/bin/docker")
    subprocess.run([binary, *args], input=data, text=True, check=True)


def install(only=None):
    config = ROOT / ".env"
    token = dotenv_values(config).get("RUNNER_TOKEN")
    if not token:
        token = secrets.token_urlsafe(40)
        with config.open("a") as f:
            f.write("\nRUNNER_TOKEN=" + token + "\n")
    creds = [
        {
            "id": CREDENTIAL,
            "name": "Stock intelligence runner",
            "type": "httpHeaderAuth",
            "data": {"name": "X-Stock-Token", "value": token},
        }
    ]
    workflows = [workflow(name, cron) for name, cron in JOBS.items() if only in (None, name)]
    # A single added workflow reuses the credential that is already in n8n.
    imports = (
        [("workflow", workflows)] if only else [("credentials", creds), ("workflow", workflows)]
    )
    for kind, items in imports:
        # No token in process arguments, exported workflows or terminal output.
        script = (
            "set -eu; umask 077; f=$(mktemp /tmp/stocks.XXXXXX); "
            'trap \'rm -f "$f"\' EXIT; cat > "$f"; n8n import:' + kind + ' --input="$f"'
        )
        docker("exec", "-i", CONTAINER, "sh", "-c", script, data=json.dumps(items))
    for item in workflows:
        docker("exec", CONTAINER, "n8n", "publish:workflow", "--id=" + item["id"])
    docker("restart", CONTAINER)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", choices=JOBS, help="add or update one workflow")
    install(parser.parse_args().only)
