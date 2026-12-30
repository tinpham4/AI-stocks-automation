export PATH := $(PATH):$(HOME)/.docker/bin
DOCKER := $(if $(wildcard $(HOME)/.docker/bin/docker),$(HOME)/.docker/bin/docker,docker)
PY = env -u DATABASE_URL -u DATABASE_OWNER_URL -u DATABASE_READER_URL PYTHONPATH=src .venv/bin/python

.PHONY: install test lint verify services-up services-down migrate workflows start prices news
.PHONY: reviewer compare-lessons reports learning filings ingest-prices ingest-sec sec-summary parse-document check-dashboard

install:
	.venv/bin/python -m pip install -e '.[dev,dashboard]'

test:
	$(PY) -m pytest

lint:
	$(PY) -m ruff check .
	$(PY) -m mypy src
	$(PY) -m pip check

verify: lint
	$(PY) scripts/verify.py

services-up:
	$(DOCKER) compose up -d --wait --wait-timeout 100 postgres n8n

services-down:
	$(DOCKER) compose stop

migrate: services-up
	$(PY) -m alembic upgrade head

workflows: migrate
	$(PY) automation/install.py $(if $(ONLY),--only $(ONLY))

reviewer: migrate
	$(PY) scripts/create_reviewer.py

compare-lessons:
	$(PY) -m stock_intelligence.comparison $(ARGS)

start: migrate
	$(PY) scripts/start.py

check-dashboard:
	$(PY) scripts/check_dashboard.py

prices filings news reports learning:
	$(PY) -m stock_intelligence.jobs $@

ingest-prices: prices

ingest-sec: filings

parse-document:
	$(PY) -m stock_intelligence.document_parse $(ID) $(if $(PAGE),--page $(PAGE))

sec-summary:
	@PATH="$$PATH:$$HOME/.docker/bin" docker exec -i stock-intelligence-postgres-1 \
		sh -c 'psql -X -v ON_ERROR_STOP=1 -U "$$STOCK_DB_READER_USER" -d "$$STOCK_DB_NAME"' \
		< sql/sec_summary.sql

