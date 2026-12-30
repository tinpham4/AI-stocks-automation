"""Drive the Learning tab the way a person would."""

import os

import pytest
from streamlit.testing.v1 import AppTest

from stock_intelligence.analytics import query
from stock_intelligence.memory import propose
from tests.test_memory import current, mistake


def page():
    import os

    from stock_intelligence.db import create_database_engine
    from stock_intelligence.learning_view import learning

    engine = create_database_engine(os.environ["TEST_READER_URL"])
    learning(engine, {"AMD": "AMD", "NVDA": "NVIDIA"}, {})
    engine.dispose()


def press(app, key):
    next(b for b in app.button if b.key == key).click().run()
    assert not app.exception


@pytest.fixture
def lesson(engine, ingest, reviewer, monkeypatch):
    monkeypatch.setenv("DATABASE_REVIEWER_URL", os.environ["TEST_REVIEWER_URL"])
    mistake(engine, "interpretation_direction")
    propose(ingest)
    return query(engine, "SELECT id FROM current_lessons WHERE rule='interpretation_direction'")[0][
        "id"
    ]


def test_review_buttons(lesson, reader):
    app = AppTest.from_function(page, default_timeout=30).run()
    assert not app.exception
    press(app, f"approve-{lesson}-1")
    assert current(reader, lesson)["status"] == "verified"
    assert app.success[0].value == f"Lesson {lesson} verified."

    field = next(
        t
        for t in app.text_input
        if t.label == "Lesson wording" and f"-{lesson}-2" in t.proto.form_id
    )
    field.set_value("Costs $5 more than before.")
    press(app, f"correct-{lesson}-2")
    assert "Leave figures out" in app.warning[0].value
    assert current(reader, lesson)["version"] == 2

    press(app, f"archive-{lesson}-2")
    assert current(reader, lesson)["status"] == "archived"
    choice = next(s for s in app.selectbox if f"-{lesson}-3" in s.proto.form_id)
    choice.set_value(2)
    press(app, f"rollback-{lesson}-3")
    restored = current(reader, lesson)
    assert restored["status"] == "verified" and restored["version"] == 4


def test_tab_is_read_only_without_a_reviewer(engine, monkeypatch):
    monkeypatch.delenv("DATABASE_REVIEWER_URL", raising=False)
    app = AppTest.from_function(page, default_timeout=30).run()
    assert not app.exception and not app.button
    assert "Viewing only" in app.info[0].value


def test_dismiss_a_mistake_and_write_a_lesson(lesson, engine, reader):
    app = AppTest.from_function(page, default_timeout=30).run()
    box = next(s for s in app.selectbox if s.label == "Look at a mistake")
    index = next(i for i, o in enumerate(box.options) if "contradicts" in o and "review" in o)
    box.select_index(index).run()
    next(b for b in app.button if b.label == "Not a mistake").click().run()
    assert not app.exception and app.success[0].value == "Marked as dismissed."
    states = query(
        reader,
        "SELECT DISTINCT state FROM current_mistakes WHERE rule='interpretation_direction'",
    )
    assert {"state": "dismissed"} in states

    text = "Mention cash flow when it is available."
    next(t for t in app.text_input if t.label == "Lesson").set_value(text)
    next(b for b in app.button if b.label == "Add to review list").click().run()
    assert not app.exception
    row = query(reader, "SELECT status FROM current_lessons WHERE lesson=:t", t=text)
    assert row == [{"status": "pending"}]
