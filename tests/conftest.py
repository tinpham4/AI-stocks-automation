"""Logins for the disposable database that scripts/verify.py creates."""

import os

import pytest

from stock_intelligence.db import create_database_engine


def login(name):
    url = os.getenv(name)
    if not url:
        pytest.skip(f"requires an isolated {name}")
    engine = create_database_engine(url)
    yield engine
    engine.dispose()


@pytest.fixture
def engine():
    yield from login("TEST_DATABASE_URL")


@pytest.fixture
def ingest():
    yield from login("TEST_INGEST_URL")


@pytest.fixture
def reader():
    yield from login("TEST_READER_URL")


@pytest.fixture
def reviewer():
    yield from login("TEST_REVIEWER_URL")
