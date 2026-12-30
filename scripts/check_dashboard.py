"""Exercise every view against a populated local reader database."""

from streamlit.testing.v1 import AppTest

app = AppTest.from_file("../dashboard.py", default_timeout=40).run()


def html():
    return " ".join(e.proto.body for e in app.get("html"))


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
            assert "class='last'>$" in html() and len(app.get("plotly_chart")) == 2
            assert "Net margin" in html()
            app.get("segmented_control")[2].set_value("20D").run()
            check()
        if view == "Financials":
            assert "class='statement'" in html() and "Diluted EPS" in html()
        if view in ("Filings", "Activity"):
            assert len(app.dataframe[0].value)
        if view == "Filings":
            app.selectbox[0].select_index(0).run()
            check()
            assert app.code
        if view == "Daily report":
            assert app.get("download_button")
        if view == "Research":
            assert "Zero-return baseline error" in html()
        print(symbol, view, "OK")
