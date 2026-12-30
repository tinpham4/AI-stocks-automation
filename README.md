# AI Stock Market Intelligence Platform

## About this project

I'm a data science student at the University of Minnesota, and this is my project for keeping track of two stocks, AMD and NVIDIA.

Every weekday it grabs their prices, SEC filings, and press releases, puts everything in a PostgreSQL database, and makes a short daily report for each company. Then I can look at all of it in a Streamlit dashboard called Chipwatch.

It all runs on my Mac, and that includes the AI model.

I'm not trying to predict the stock price here. I care more about the numbers being right and being able to trace each one back to where it came from. It doesn't place any trades, and nothing in here is financial advice.

Built with Python, PostgreSQL, Docker, n8n, Ollama, Streamlit, pandas, and SQLAlchemy.

## What it does

* **Prices:** pulls daily prices and volume from Alpha Vantage
* **Filings:** pulls 10K, 10Q, and 8K filings from the SEC, plus the financial numbers inside them
* **Earnings documents:** saves the earnings release, and the call transcript and slides when it can find them
* **News:** pulls press releases from AMD and NVIDIA
* **Daily report:** a small AI model on my laptop picks what to lead with, and the facts come from my database
* **Alerts:** saves a notification for a big price move, a new filing, earnings, certain news, or a new report
* **Dashboard:** shows prices, quarterly financials, a side by side comparison, news, filings, reports, a backtest, and the job history

## How it works

```
Alpha Vantage, SEC, company websites
  ↓
Python downloads the data and checks it
  ↓
Raw files saved on my laptop, info about them saved in PostgreSQL
  ↓
Clean data goes into PostgreSQL
  ↓
Python does the math (growth, margins, moving averages)
  ↓
Ollama picks what the daily report should focus on
  ↓
Streamlit dashboard
```

n8n is what runs the jobs on a schedule. These are the times, Monday through Friday, Chicago time:

* 5:30 PM: filings
* 6:00 PM: news
* 6:10 PM: prices
* 6:20 PM: reports
* 6:30 PM: learning (checks the reports, proposes lessons, scores forecasts)

My laptop has to be on with `make start` running, or the jobs won't go through.

## How I keep the AI from making stuff up

AI models can get numbers wrong and still sound sure about it, so I don't let this one write any numbers. It doesn't even write the sentences.

Python does the math first and writes out the facts, each one with its source. Then the model gets that list and picks three things:

1. Which fact should go first
2. Which interpretation fits, from a list that's already written
3. Which headline matters the most, if there are any

If it answers with something that wasn't on the list, the report gets thrown out. The report also has a section for what's missing, so if I don't know why the stock moved, it says that.

Every attempt gets saved, even the failed ones. `make learning` then checks each saved report with fixed Python rules: do the numbers match, was the data fresh, did it brag about growth while margins fell. Anything it finds goes in a table with the evidence. A surprising stock move never counts as a mistake. If the same kind of mistake can be avoided next time, it becomes a proposed lesson.

The model is `qwen2.5:3b`, which is small enough to run on my M2 Mac with 8 GB of memory.

## How it learns

It doesn't retrain the model. It keeps a list of lessons.

1. A mistake turns into a proposed lesson, using text I wrote ahead of time.
2. I approve, reword or reject it in the Learning tab. Nothing gets used until I approve it, and PostgreSQL blocks the pipeline's login from approving anything.
3. The next report gets up to three approved lessons that fit. Some also make Python add a missing fact, like how margins changed.
4. The Learning tab counts how often that mistake showed up before and after.

Every change to a lesson is a new version, so I can always go back. Older lessons slowly count for less.

There's also a small live forecast for the next trading day. It's saved before the market opens, scored after it closes, and compared to just guessing zero. It's an experiment and stays out of the reports.

## First run numbers

These are from the first time I loaded everything in December 2026:

* Price rows: 200, which is 100 days for each company
* SEC filings: 235 (149 for AMD, 86 for NVIDIA)
* Financial numbers from those filings: 22,225
* Full filing documents saved: 8

I ran the price job again after that and it stayed at 200 rows. If a row is already there, it gets updated instead of added twice, so it's safe to rerun.

## Things that were tricky

**There's no Q4 report.** Companies file a 10Q for the first three quarters and then a 10K for the whole year. So to get Q4, I take the full year and subtract the first nine months. The dashboard says when a number was made that way.

**Their quarters don't match the calendar.** AMD and NVIDIA both have fiscal years that run 52 or 53 weeks, and they end at different times. I use the exact start and end dates from the filings instead of guessing from the month.

**Errors can look like they worked.** When you hit the Alpha Vantage limit, it still sends back a normal 200 response with a message inside. My code looks for that message so it doesn't save it as price data.

**The backtest can't peek.** The Research tab tests a simple ridge regression on old prices. For each day, it only gets to see the days before it. It also gets compared to just guessing zero every time, so I can tell if it's doing anything useful.

## How to run it

You'll need:

* Python 3.12
* Docker
* [Ollama](https://ollama.com)
* A free [Alpha Vantage API key](https://www.alphavantage.co/support/#api-key)

I've only run this on a Mac.

### 1. Make your settings file

```bash
cp -n .env.example .env
```

Open `.env` and replace everything that says `change-me`. You can make a random password with `openssl rand -hex 24`. A few things to know:

* The three database passwords also have to match inside the three `DATABASE` URLs
* Put your API key in `ALPHA_VANTAGE_API_KEY`
* Put your own email in `SEC_USER_AGENT`, since the SEC wants to know who's asking
* If port 5432 is already taken, change `POSTGRES_PORT` and the port in all three URLs. I use 5433 on mine
* Pick your passwords before you start Docker, because changing them in `.env` later won't change them in the database
* Don't change `N8N_ENCRYPTION_KEY` after setup, or n8n can't read its saved login anymore

Git ignores `.env`, so your keys stay on your computer.

### 2. Install everything

```bash
python3.12 -m venv .venv
source .venv/bin/activate
make install
```

### 3. Set up the database and the schedules

```bash
make workflows
```

This starts PostgreSQL and n8n in Docker, creates the tables, and adds the five scheduled jobs to n8n.

Then make the separate login the Learning tab uses to save your reviews:

```bash
make reviewer
```

### 4. Start it

```bash
make start
```

Keep that terminal open. The dashboard is at http://127.0.0.1:8501, but it'll be empty the first time.

### 5. Load the data

In a second terminal, from the project folder:

```bash
ollama pull qwen2.5:3b
make prices
make filings
make news
make reports
```

Run reports last, since it needs the prices and filings first. You only have to download the model once.

### Other commands

```bash
make sec-summary      # latest quarter for both companies
make learning         # check reports, propose lessons, score and make forecasts
make compare-lessons  # replay saved reports with approved lessons, saves nothing
make reviewer         # create the login that can approve lessons
make test             # run the tests
make lint             # check the code
make verify           # lint, then test on a temporary database
make check-dashboard  # click through every tab, needs data loaded
make services-down    # stop Docker
```

## Project structure

```
dashboard.py              the Streamlit app
compose.yaml              PostgreSQL and n8n in Docker
Makefile                  all the commands above
automation/install.py     adds the scheduled jobs to n8n
scripts/                  start and check scripts
migrations/               database table changes
sql/sec_summary.sql       query for the latest quarter
src/stock_intelligence/
    ingestion/            downloads and checks prices and SEC data
    repositories/         saves prices to the database
    services.py           runs the price job
    sec_service.py        runs the SEC job
    sources.py            news and earnings documents
    analytics.py          growth, margins, moving averages, backtest
    reports.py            daily report
    evaluation.py         checks saved reports for mistakes
    market_calendar.py    which days the market is open
    memory.py             lessons: proposing, reviewing, picking
    comparison.py         reports with and without lessons
    forecasts.py          live forecasts and scoring
    learning_view.py      the Learning tab
    jobs.py               runs the jobs n8n asks for
tests/                    tests
```

There's more on the design in the [architecture notes](docs/architecture.md) and more on the tables in the [data dictionary](docs/data-dictionary.md).

## What it can't do yet

* It only covers AMD and NVIDIA
* Prices are end of day, not live
* The free Alpha Vantage key gives me the last 100 days and 25 requests a day, so the backtest only has around 50 days to test on. That's not enough to prove anything
* Prices aren't adjusted for splits or dividends, so a split would look like a huge drop
* News is only what the companies put out themselves, so it's going to lean positive
* The report doesn't know about upcoming events, and it says so

## Data sources

* [Alpha Vantage](https://www.alphavantage.co/documentation/)
* [SEC EDGAR](https://www.sec.gov/search-filings/edgar-application-programming-interfaces)
* [AMD financial results](https://ir.amd.com/financial-information/financial-results)
* [NVIDIA financial reports](https://investor.nvidia.com/financial-info/financial-reports/default.aspx)

This is a student project. It isn't connected to AMD, NVIDIA, Alpha Vantage, or the SEC.
