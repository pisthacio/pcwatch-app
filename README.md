# PCWATCH: PC Component Price Tracker

A Django + SQLite web app that shows PC component prices from a few trusted sellers, keeps a price
history, and lets logged-in users set a target price and get alerted when it is reached.
Built as a Combined DBMS + Full Stack project.

* **Frontend:** HTML, CSS, JavaScript (`fetch` for AJAX)
* **Backend:** Python, Django (URLs, views, templates, ModelForms)
* **Database:** SQLite (`db.sqlite3`), schema managed only by Django migrations
* **Roles:** `Admin` and `User`, enforced on the server

> All sellers, prices and users are **synthetic demo data**. Seller names are fictional.

## Features

| Area | What it does |
|---|---|
| Browse (no login) | Categories, filters (brand, price, seller), sort, search with live suggestions, 30-day price chart, per-seller price table |
| Accounts | Sign up, log in, log out (POST + CSRF) |
| User role | Track a part at a target price (AJAX, no reload), update/remove alerts, in-app notifications, email alert |
| Admin role | CRUD for components, sellers and listings (ModelForms), "Update prices now" button |
| Price engine | `python manage.py update_prices`: simulated or store-JSON fetchers, price history, alerts fire once |
| Database | 8 tables, 2 many-to-many links (junction tables), PK/FK/UNIQUE/NOT NULL/DEFAULT/CHECK |

## Setup

Requires Python 3.10+.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

python manage.py migrate           # creates db.sqlite3 (this repo already includes one with demo data)
python manage.py seed_data         # loads synthetic demo data (use --reset to start over)
python manage.py runserver         # open http://127.0.0.1:8000/
```

Demo logins (development only, change them before any real deployment):

| Role | Username | Password |
|---|---|---|
| Admin | `admin` | `Admin@12345` |
| User | `demo_user` | `Demo@12345` |

### Update prices

```bash
python manage.py update_prices                  # all active sellers
python manage.py update_prices --only-tracked   # only tracked or featured parts
```

Run it on a schedule (cron / Windows Task Scheduler / PythonAnywhere "Tasks"), for example every 6 hours.
Alert emails print in the terminal (console backend), so no email setup is needed for a demo.

### Tests

```bash
python manage.py test        # 40 tests
```

## How prices are fetched

The website **never** fetches prices; it only reads the database. The update job fetches and saves them.

* `simulated`: realistic random price moves (default; used by the demo sellers).
* `json`: reads a store's public catalog JSON (Shopify-style `products.json`). Set a seller's
  *Fetch method* to JSON, give its JSON address, and set each listing's *product handle*.
  Check the site's `robots.txt` and terms first. This fetcher is tested against sample JSON, **not** against a live store.

Code: `tracker/fetchers.py`, `tracker/services.py`.

## Project layout

```
pcwatch/            project settings and root URLs
tracker/            the app: models, forms, views, urls, roles, fetchers, services, tests
  management/commands/   update_prices, seed_data
  migrations/            0001_initial (8 tables), 0002_create_roles
templates/          base + pages; manage/ = Admin role pages
static/             css/style.css, js/app.js
sql/                queries.sql (18 queries), run_queries.py, meanings.txt
docs/               REPORT, DATABASE_DESIGN, LEARNING_GUIDE, SUBMISSION_CHECKLIST,
                    ER diagram, schema.sql, sql_evidence.md, screenshots/
db.sqlite3          the SQLite database used by the app
```

## Using the database in DB Browser for SQLite

1. Stop the Django server.
2. Make a copy of `db.sqlite3` (backup).
3. Open `db.sqlite3` in DB Browser and use *Browse Data* and *Execute SQL* (`sql/queries.sql`).
4. Do not change table structure there; change models and run `makemigrations` + `migrate` instead.

## Deploying (example: PythonAnywhere free account)

1. Upload or `git clone` the repo; create a virtualenv; `pip install -r requirements.txt`.
2. Set environment variables: `DJANGO_SECRET_KEY` (a long random string), `DJANGO_DEBUG=0`,
   `DJANGO_ALLOWED_HOSTS=<yourname>.pythonanywhere.com`,
   `DJANGO_CSRF_TRUSTED_ORIGINS=https://<yourname>.pythonanywhere.com`.
3. `python manage.py migrate`, `python manage.py seed_data`, `python manage.py collectstatic`.
4. In the Web tab: set the WSGI file to use `pcwatch.settings`, and add a static files mapping
   `/static/` → `<project>/staticfiles`.
5. Change the demo passwords (`python manage.py changepassword admin`).
6. Add a scheduled task: `python manage.py update_prices`.

# pc-watch
