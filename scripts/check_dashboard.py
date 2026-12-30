"""Exercise every view against a populated local reader database."""

from streamlit.testing.v1 import AppTest

app = AppTest.from_file("../dashboard.py", default_timeout=40).run()


def check():
    assert not app.exception and not app.error, (app.exception, app.error)


check()
for symbol in ("AMD", "NVDA"):
    app.get("segmented_control")[0].set_value(symbol).run()
    check()
    for view in app.get("segmented_control")[1].options:
        app.get("segmented_control")[1].set_value(view).run()
        check()
        if view == "Overview":
            assert len(app.metric) >= 4 and len(app.get("plotly_chart")) == 2
            app.get("segmented_control")[2].set_value("20D").run()
            check()
        if view in ("Financials", "Filings", "Activity"):
            assert len(app.dataframe[0].value)
        if view == "Filings":
            app.selectbox[0].select_index(0).run()
            check()
            assert app.code
        if view == "Daily report":
            assert app.get("download_button")
        if view == "Research":
            assert len(app.metric) == 3
        if view == "Learning":
            assert any("Verified lessons" in e.proto.body for e in app.get("html"))
        print(symbol, view, "OK")
