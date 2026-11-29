# Pasada

Trip logs, fares and short-collection checks for a jeepney cooperative in Pangasinan. **Sample project for ELEC 4 (Python)**, built as a model of what a finished group project should include.

> Case study (made up): the *Kapatiran Jeepney Transport Cooperative* runs 40 jeepneys on 21 routes out of Dagupan City. Drivers report trips on paper, so operators only learn on boundary day that a unit came up short, and nobody can say which routes lose riders when it rains. Pasada lets drivers log each trip, imports the CSV logs uploaded from their phones through a data pipeline, and shows the office what each route earns. Drivers can also pay the day's boundary online through Xendit (test mode), and passengers can book a jeepney special trip, a tricycle, a motorcycle taxi or a car and watch it come to them on a live map.

**Live demo:** https://pasada-xn51.onrender.com (Render free plan; the first visit after it sleeps takes about a minute) · **Architecture:** https://pasada-xn51.onrender.com/architecture

All names, plates and numbers are invented. The fare rule is a sample for the class, not an official LTFRB fare matrix.

---

## Contents

1. [Features](#features)
2. [Tech stack](#tech-stack)
3. [Getting started (Windows)](#getting-started-windows)
4. [Checking installed packages: pip list and pip freeze](#checking-installed-packages-pip-list-and-pip-freeze)
5. [Flask vs python -m http.server](#flask-vs-python--m-httpserver)
6. [Sample data and test accounts](#sample-data-and-test-accounts)
7. [Live demo checklist](#live-demo-checklist-presentation-day)
8. [The data pipeline](#the-data-pipeline)
9. [Business rules](#business-rules)
10. [REST API](#rest-api)
11. [External APIs](#external-apis)
12. [Testing (unittest)](#testing-unittest)
13. [Project structure](#project-structure)
14. [Where each Python topic is used](#where-each-python-topic-is-used)
15. [AI slop: before and after](#ai-slop-before-and-after)
16. [Deployment](#deployment-free-tier)
17. [Online boundary payment (Xendit, test mode)](#online-boundary-payment-xendit-test-mode)
18. [Maps, routing, booking and live tracking](#maps-routing-booking-and-live-tracking)
19. [Security notes](#security-notes)
20. [Contributors](#contributors)

---

## Features

| Role | Can do |
|---|---|
| **Admin** (cooperative office) | Live map of every unit, dashboard for all routes, add and suspend routes, assign drivers to jeepneys, run the data pipeline, create accounts, see every boundary and online payment |
| **Operator** (jeepney owner) | Dashboard, trips, boundaries and a live map of their own units only |
| **Driver** | Sign up, see their jeepney and fare, log trips, see their own trips, pay the boundary online (GCash, Maya, QR Ph or card, test mode); go available, accept ride requests, share their phone's location during a ride |
| **Passenger** | Sign up, book a ride (jeepney special trip, tricycle, motorcycle taxi or car) with a fare quote for each, track the vehicle live on the map, cancel, see past rides |
| Everyone | Fare table and fare checker (`/fares`) |

Pages: `/` (log in / sign up), `/dashboard`, `/book`, `/bookings/<id>`, `/rides`, `/live`, `/trips`, `/boundaries`, `/jeepneys`, `/routes`, `/fares`, `/pipeline`, `/accounts`, `/architecture`, `/compare`.

Long lists are split into pages: trips (25 a page), boundaries, jeepneys, accounts (25), a passenger's rides (10), a driver's past rides (10) and pipeline runs (10). The page links keep the filters you chose (route, dates, status, role, search), and a page number past the end shows the last page. The database only sends the rows on the page (`LIMIT` and `OFFSET`, see `pasada/pagination.py`).

## Tech stack

| Part | Choice |
|---|---|
| Language | Python 3.10 or newer |
| Web framework | Flask 3 (blueprints for pages and the API, Jinja templates) |
| Database | SQLite through the built-in `sqlite3` module |
| HTTP client | `requests` (Open-Meteo, Nager.Date and Xendit) |
| Online payment | Xendit Invoices API, **test mode** (GCash, Maya, QR Ph, cards) |
| Maps | MapLibre GL JS with OpenFreeMap tiles (OpenStreetMap data): free, no key |
| Routing and place search | OSRM (FOSSGIS server), optional OpenRouteService key, Nominatim: free, no credit card |
| Settings | `python-dotenv` reads `.env` |
| Passwords | Werkzeug `generate_password_hash` (scrypt, salted) |
| Tests | built-in `unittest` |
| Production server | `gunicorn` (on Render or Railway) |
| Diagram | Mermaid (pipeline page) |

## Getting started (Windows)

```powershell
# 1. Check Python (3.10 or newer)
py -3 --version

# 2. Get the code
git clone https://github.com/<your-group>/pasada.git
cd pasada

# 3. Virtual environment
py -3 -m venv .venv
.venv\Scripts\activate

# 4. Install the packages
pip install -r requirements.txt

# 5. Run the tests first
python -m unittest

# 6. Start the web app
python app.py
```

Open http://127.0.0.1:5000. On the first start the app creates `data/pasada.db`, loads the sample data and writes sample CSV trip logs into `data/raw/`.

macOS / Linux: use `python3` instead of `py -3`, and `source .venv/bin/activate`.

Other ways to start Flask: `flask --app app run --debug` (auto-reload while you edit).

## Checking installed packages: pip list and pip freeze

```powershell
pip list      # every installed package and its version, as a table
pip freeze    # the same in requirements.txt format: Flask==3.1.3
```

Show `pip list` on presentation day so the panel sees Flask, requests and python-dotenv are installed. If you add a package, update the file with `pip freeze > requirements.txt` (inside the virtual environment, so only the project's packages are listed).

`requirements.txt` in this project:

```
Flask==3.1.3
requests==2.34.2
python-dotenv==1.2.3
gunicorn==23.0.0     # used only on the host; on Windows it installs but is not used
```

## Flask vs python -m http.server

| | `python -m http.server` | Flask (`python app.py`) |
|---|---|---|
| What it does | Serves files from a folder as they are | Runs Python code for each request |
| Log in, forms, database, API | No | Yes |
| Install | Nothing (built into Python) | `pip install Flask` |
| Used in this project for | Viewing the static pipeline report in `docs/` | The whole app |

Try both:

```powershell
python scripts/run_pipeline.py                        # runs the pipeline and writes docs/pipeline-report.html
python -m http.server 8000 --directory docs           # or: py -3 -m http.server 8000 --directory docs
# open http://localhost:8000/pipeline-report.html
```

## Sample data and test accounts

The first start (or `python scripts/seed.py`) creates:

| Table | Rows | Notes |
|---|---|---|
| users: **admin** | **20** | `admin01@pasada.test` … `admin20@pasada.test` |
| users: **operator** | **20** | `operator01@pasada.test` … `operator20@pasada.test`, 2 jeepneys each |
| users: **driver** | **70** | `driver01` … `driver40` drive jeepneys (37 to 40 have none yet); `driver41` … `driver50` tricycles, `driver51` … `driver60` motorcycle taxis, `driver61` … `driver70` cars |
| users: **passenger** | **20** | `passenger01@pasada.test` … `passenger20@pasada.test` |
| routes | 22 | 21 active out of Dagupan City, 1 suspended |
| jeepneys | 40 | 36 with a driver |
| trips | about 900 | 12 days of trips, with rain on 3 days and about 8% short collections |
| boundaries | about 370 | one per jeepney per working day; ₱900 to ₱1,300 a day by seat count; the last 3 days are unpaid (about 90 rows), older ones were paid in cash |
| online_payments | 0 | filled when a driver pays online |
| vehicles | 70 | the 40 jeepneys (for special trips) plus 10 tricycles, 10 motorcycle taxis and 10 cars, parked around Dagupan, Calasiao, Mangaldan, Binmaley, Lingayen and San Carlos |
| bookings | 30 | past rides of the passengers (27 completed, 3 cancelled); new ones are added as passengers book |
| trail_points | 0 | GPS points drivers' phones send during a ride |
| raw CSV files | 6 | the last 2 days, in `data/raw/YYYY-MM/week-N/`, for the pipeline to import |

**Every sample account uses the password `Pasada@2026`.** The data is the same every time, so these always work:

| Role | Email | Name | Notes |
|---|---|---|---|
| Admin | admin01@pasada.test | Jomar Caguioa | |
| Admin | admin02@pasada.test | Jocelyn Manzano | |
| Operator | operator01@pasada.test | Jaypee Cayabyab | owns 2 jeepneys |
| Operator | operator02@pasada.test | Tessa Castro | |
| Driver | driver01@pasada.test | Boyet Muñoz | Hataw Express, Dagupan to Tapuac |
| Driver | driver02@pasada.test | Shiela Ramos | |
| Driver | driver40@pasada.test | | no jeepney yet (use for the "assign driver" demo) |
| Driver | driver41@pasada.test | Jaypee Sison | tricycle TR-1581, Pantal TODA #01 |
| Driver | driver51@pasada.test | Jomar Bautista | motorcycle taxi MC-4499 |
| Driver | driver61@pasada.test | Boyet Rosario | car APA 278 |
| Passenger | passenger01@pasada.test | Jaypee Zarate | |

The login page has **Admin / Operator / Driver / Tricycle driver / Passenger** buttons that sign in with these.

`python scripts/seed.py` wipes the database and loads it again. `python scripts/seed.py --new-raw` also rewrites the CSV logs with today's dates.

## Live demo checklist (presentation day)

1. `pip list` and `python -m unittest`: all 120 tests pass.
2. `python app.py` (or open the deployed URL).
3. **Old users:** log in as `admin01`, `operator01` and `driver01`; show that each sees different pages and data.
4. **New user:** on the login page choose **New account**, pick **Driver**, and register someone the panel names. Show the "waiting for a jeepney" page.
5. **Wrong input:** a short password, a duplicate email, a trip with negative passengers.
6. As **admin**: on **Jeepneys**, assign the new driver to a unit without a driver.
7. Log in as the new driver and **log a trip**. Enter a low amount and show the "more than 10% below" warning.
8. As **admin**: open **Pipeline**, press **Run pipeline now**, explain the diagram, the 7 rows set aside and why. Press it again: 0 new trips (no duplicates).
9. `python scripts/run_pipeline.py` then `python -m http.server 8000 --directory docs` to show the static report.
10. **Online boundary payment:** log in as `driver01`, press **Pay boundary online** on a day, choose GCash on Xendit's test checkout, then **Proceed to Pay**. Pasada comes back with "Boundary paid. Receipt BR-…". Log in as `operator01` and show the day as paid.
11. **Book and track a ride:** log in as `passenger01`, open **Book a ride**, choose Dagupan City Plaza and Calasiao, compare the four fares, book a tricycle, then press **Demo: let a sample driver accept**. Watch the tricycle drive to the pickup and on to Calasiao. In another browser log in as `admin01` and open **Live map**.
12. **Real GPS:** on a phone, log in as `driver41`, set **Available**, press **Share my location**, and accept a ride a passenger books; the passenger's map follows the phone.
13. Open `/architecture`.

## The data pipeline

```mermaid
flowchart LR
  raw[("data/raw/<br/>CSV files")] --> A[1 Acquire] --> C[2 Clean] --> V[3 Validate] --> D[4 Deduplicate] --> E[5 Enrich] --> S[6 Store] --> R[7 Report]
  V -. bad rows .-> X[[data/rejects/run-N-rejects.csv]]
  D -. repeats .-> X
  W([Open-Meteo rainfall]) -.-> E
  H([Nager.Date holidays]) -.-> E
  S --> DB[(SQLite trips)]
```

| Stage | Class | What it does |
|---|---|---|
| 1 Acquire | `AcquireStage` | Finds every `.csv` under `data/raw/` with the recursive `find_csv_files()`; reads rows with a generator |
| 2 Clean | `CleanStage` | Trims spaces; `abc-123` → `ABC 123`; `dgp-cal` → `DGP-CAL`; drops blank lines |
| 3 Validate | `ValidateStage` | Dates, `5:45` → `05:45`, numbers, money; plate, route and driver must exist and match |
| 4 Deduplicate | `DeduplicateStage` | A `set` of (jeepney, date, time) removes repeated lines |
| 5 Enrich | `EnrichStage` | Expected fare, rainfall, holiday flag |
| 6 Store | `StoreStage` | Inserts in one transaction; trips already stored are skipped |
| 7 Report | `ReportStage` | Totals per route, trips under 90% of the expected fare, reasons for rejected rows |

Every stage inherits from `PipelineStage` (`pasada/pipeline/base.py`) and overrides `process()`. `PipelineStage.run()` times the stage and turns unexpected errors into `StageFailed`. A bad row raises `RowRejected`, is saved with its reason, and the run continues.

CSV format (one file per upload):

```csv
date,time,plate,route,driver_email,regular,discounted,collected
2026-11-26,5:45,LTT 762,DGP-TAP,driver01@pasada.test,7,1,100
```

The sample files include 6 bad rows and 1 repeated line on purpose: unknown plate, `25:10` time, negative passengers, wrong driver, a future date, and a blank amount.

Run it from the **Pipeline** page, from `POST /api/pipeline/run`, or with `python scripts/run_pipeline.py`. Each run is saved in `pipeline_runs`.

## Business rules

- **Fare (sample rule):** ₱13.00 for the first 4 km, plus ₱1.80 for every started kilometer after that, rounded to the nearest 25 centavos. Students, seniors and PWD pay 20% less.
- **Expected collection** = regular passengers × regular fare + discounted passengers × discounted fare (end-to-end fare of the route).
- **Short trip:** collected less than 90% of expected.
- A jeepney has at most one driver, and a driver drives one jeepney. One trip per jeepney per date and departure time.
- Trip dates cannot be in the future.

## REST API

JSON everywhere. Log in through `/api/auth/login`; the session cookie is then sent automatically (curl: `-c cookies.txt -b cookies.txt`). Errors look like `{"error": "...", "details": {"field": "message"}}`.

**Pages.** `GET /api/users`, `/api/jeepneys`, `/api/trips`, `/api/boundaries`, `/api/bookings` and `/api/pipeline/runs` take `?page=` and `?per_page=` (default 20, at most 100). With either one, the list holds only that page and the reply adds `"pagination": {"page", "per_page", "total", "pages", "has_prev", "has_next"}`. Without them, the reply is the same as before (the whole list, or `?limit=` rows).

| Method | Path | Who | Notes |
|---|---|---|---|
| GET | `/api/health` | anyone | |
| POST | `/api/auth/register` | anyone | `{full_name, email, phone?, password}`, always a driver |
| POST | `/api/auth/login` | anyone | `{email, password}` |
| POST | `/api/auth/logout` | anyone | 204 |
| GET | `/api/me` | signed in | user, and the jeepney for drivers |
| GET, POST | `/api/users` | admin | `?role=&q=`; create any role |
| GET | `/api/routes` | anyone | `?active=1`; includes fares |
| POST | `/api/routes` | admin | `{code, origin, destination, distance_km}` |
| PUT | `/api/routes/<id>` | admin | `{active: true/false}` |
| GET | `/api/fare?km=12.5` | anyone | regular and discounted fare |
| GET | `/api/jeepneys` | admin, operator | operators get their own |
| PUT | `/api/jeepneys/<id>/driver` | admin | `{driver_id}` or `{driver_id: null}` |
| GET | `/api/trips` | signed in | `?route=&from=&to=&source=&limit=`; scoped by role |
| POST | `/api/trips` | driver | `{trip_date, departure_time, regular_pax, discounted_pax, fare_collected}` |
| GET | `/api/stats?days=14` | admin, operator | dashboard numbers |
| POST | `/api/pipeline/run` | admin | runs the pipeline |
| GET | `/api/pipeline/runs` | admin | last 10 runs |
| GET | `/api/holidays/<year>` | anyone | PH holidays |
| GET | `/api/places?q=` | signed in | landmarks, then OpenStreetMap (Nominatim); call on submit only |
| POST | `/api/rides/estimate` | signed in | `{pickup, dropoff, passengers?}` → road route and a fare for every vehicle type |
| GET | `/api/bookings` | signed in | `?status=active`; passengers see theirs, drivers theirs, operators their units', admins all |
| POST | `/api/bookings` | passenger | `{pickup, dropoff, vehicle_type, passengers?}`; one active ride at a time (409) |
| GET | `/api/bookings/<id>` | involved users | status, route, vehicle position, progress along the route |
| POST | `/api/bookings/<id>/accept` | driver | same vehicle type only; works out the route to the pickup |
| POST | `/api/bookings/<id>/start` | assigned driver | passenger on board |
| POST | `/api/bookings/<id>/complete` | assigned driver | |
| POST | `/api/bookings/<id>/cancel` | passenger, driver, admin | before the trip starts |
| POST | `/api/bookings/<id>/simulate` | passenger, admin, driver | class demo: a sample driver accepts and the server drives the route |
| GET | `/api/rides/open` | driver | requests for their vehicle type, nearest pickup first, within 15 km |
| GET | `/api/vehicles/me` | driver | |
| PUT | `/api/vehicles/me/status` | driver | `{status}`: available or offline |
| POST | `/api/vehicles/me/location` | driver | `{lat, lng, heading?}` from the phone; Pangasinan only |
| GET | `/api/vehicles/live` | admin, operator | every unit's position and the rides in progress |
| GET | `/api/boundaries` | signed in | `?status=unpaid&limit=`; scoped by role, with totals |
| GET | `/api/payments/online/status` | signed in | is Xendit set up, and in which mode |
| POST | `/api/boundaries/<id>/pay-online` | driver | creates a Xendit test invoice; returns `checkout_url` (reuses an open one) |
| POST | `/api/boundaries/confirm` | driver | `{external_id}`; asks Xendit for the invoice and marks the boundary paid |
| POST | `/api/webhooks/xendit` | Xendit | optional; needs `x-callback-token` |

```powershell
curl.exe -c cookies.txt -H "Content-Type: application/json" -d "{\"email\":\"driver01@pasada.test\",\"password\":\"Pasada@2026\"}" http://127.0.0.1:5000/api/auth/login
curl.exe -b cookies.txt "http://127.0.0.1:5000/api/trips?limit=5"
curl.exe -b cookies.txt "http://127.0.0.1:5000/api/trips?page=2&per_page=10"
```

## External APIs

Both are free, need no key, and are listed on free-apis.github.io.

| API | Used for | If it is down |
|---|---|---|
| [Open-Meteo](https://open-meteo.com) `GET /v1/forecast?daily=precipitation_sum` for Dagupan (16.043, 120.333) | Rainfall on each trip date | Rain is left blank; the run still succeeds |
| [Nager.Date](https://date.nager.at) `GET /api/v3/PublicHolidays/{year}/PH` | Holiday flag on trips | Built-in list of fixed-date PH holidays |

Code: `pasada/services/external.py`. Both services take a `session` argument, so tests pass a fake one and never use the internet.

Payments use a third API, Xendit (test mode, needs a key): see [Online boundary payment](#online-boundary-payment-xendit-test-mode). Maps, routing and place search are in [Maps, routing, booking and live tracking](#maps-routing-booking-and-live-tracking).

## Testing (unittest)

```powershell
python -m unittest            # all tests
python -m unittest -v         # one line per test
python -m unittest tests.test_pipeline
```

120 tests (see `docs/test-results.txt`):

| File | Covers |
|---|---|
| `tests/test_fares.py` | fare steps, discount, rounding, bad distances |
| `tests/test_validation.py` | users, trips, routes, plates, phones, times |
| `tests/test_external.py` | both APIs with fake sessions: success, caching, HTTP errors, offline |
| `tests/test_pipeline.py` | recursion over nested folders, each stage, inheritance, a full run, running twice, offline run, failed run |
| `tests/test_payments.py` | Xendit client with a fake session: key checks, invoice create and read, errors, callback token |
| `tests/test_pagination.py` | reading `?page=` safely, page counts, the page-number links, `LIMIT`/`OFFSET` pages that cover every row once, a page past the end |
| `tests/test_rides.py` | distances, headings and positions along a route; sample fares; the trip simulation; OSRM, OpenRouteService and Nominatim with fake sessions, fallbacks, cache and the 1-request-per-second throttle |
| `tests/test_app.py` | the Flask app with the full sample data: 20+ users per role, login per role, new sign-up, roles, trips, admin actions, pipeline API, public endpoints, boundary payment from checkout to receipt, a booked ride from request to completed with GPS updates, cancelling, a simulated ride, who may see which ride, the live map, list pages that keep their filters and stay inside each role's own rows |

## Project structure

```
pasada/
├─ app.py                   entry point (python app.py, gunicorn app:app)
├─ pasada/
│  ├─ __init__.py           create_app() factory
│  ├─ config.py             settings from .env
│  ├─ db.py                 sqlite3 connection and schema
│  ├─ auth.py               @login_required, @roles_required
│  ├─ views.py              pages
│  ├─ api.py                REST API
│  ├─ repository.py         all SQL
│  ├─ fares.py              fare rules
│  ├─ validation.py         input checks, ValidationError
│  ├─ pagination.py         ?page= reading, Page, LIMIT/OFFSET pages
│  ├─ seed.py               sample data
│  ├─ boundary_payments.py  start a checkout, confirm a payment
│  ├─ bookings.py           book, accept, track, cancel rides (database side)
│  ├─ rides.py              vehicle types, sample fares, trip simulation
│  ├─ geo.py                distances, headings, points along a route
│  ├─ services/routing.py   OSRM, OpenRouteService, Nominatim
│  ├─ services/external.py  Open-Meteo, Nager.Date
│  ├─ services/payments.py  Xendit client (test mode)
│  ├─ pipeline/             base.py, stages.py, runner.py
│  ├─ templates/            Jinja pages
│  └─ static/               css, js, img
├─ scripts/                 seed.py, run_pipeline.py
├─ tests/                   unittest files
├─ data/raw/                incoming CSV trip logs
├─ ai-slop/                 the "before" versions, never deployed
├─ docs/                    architecture.html (same page as /architecture), test-results.txt, pipeline-report.html (generated)
├─ requirements.txt
├─ .env.example
├─ render.yaml, Procfile
└─ README.md
```

## Where each Python topic is used

| Topic | Where |
|---|---|
| Functions, default arguments | `fares.py`, `validation.py` |
| Lists, tuples, dicts, sets | `ROUTES` (list of tuples) in `seed.py`; dict lookups in `ValidateStage`; `set` in `DeduplicateStage` |
| Comprehensions, generators | `fare_matrix()`; `read_rows()` yields one row at a time |
| Strings, regular expressions | `normalize_plate()`, email and phone patterns |
| Files (csv, pathlib) | pipeline input and rejects file |
| Recursion | `find_csv_files()` |
| Custom exceptions | `ValidationError`, `PipelineError` → `StageFailed`, `RowRejected`, `ExternalServiceError`, `PaymentError`, `CheckoutRefused` |
| Classes, inheritance, dataclasses | `PipelineStage` and 7 subclasses; `Row`, `PipelineContext`; `RoutingService`, `PlaceSearch` |
| Math module | `geo.py`: haversine distance, compass heading, projecting a GPS point onto a route |
| Decorators | `@login_required`, `@roles_required` |
| Modules and packages | `pasada/`, `pasada/pipeline/`, `pasada/services/` |
| Databases | `sqlite3` with `?` placeholders |
| APIs | `requests` (client for Open-Meteo, Nager.Date, Xendit) and Flask (server) |
| Testing | `unittest`, fakes, `test_client()` |
| pip | `requirements.txt`, `pip list`, `pip freeze` |

`/architecture` (also `docs/architecture.html`) shows the layers, the pipeline stages, the deployment steps and two request flows.

## AI slop: before and after

`ai-slop/` keeps the unreviewed drafts:

- `slop_dashboard.html`: neon "AI dashboard" with invented metrics.
- `slop_pipeline.py`: one function, SQL injection, bare `except`, mutable default argument.
- `NOTES.md`: every problem and its fix.

A second pair on `/compare` shows the login screen: the first version let one route board outshout the product name; the fix puts the brand first, then a one-line purpose, then the routes as small supporting boards, and puts the form on the first screen of a phone.

Side by side: `/compare`. **Never deploy `ai-slop/`**; Flask only serves `pasada/static/`.

## Deployment (free tier)

**Render** (free web service):

1. Push to GitHub. Check that `.env` and `data/*.db` are not in the commit.
2. render.com → **New → Blueprint** → pick the repo. `render.yaml` installs the requirements, starts `gunicorn app:app`, sets a random `SECRET_KEY` and checks `/api/health`.
3. Open the `.onrender.com` URL; this project runs at https://pasada-xn51.onrender.com (the first visit after a sleep takes about a minute).
4. A public repository URL does not auto-deploy. After you push, open the service on Render and choose **Manual Deploy → Deploy latest commit**, or connect your GitHub account to Render to deploy on every push.

**Railway** works with the included `Procfile`. Vercel is built for static sites and serverless functions, so it does not fit a Flask app with a SQLite file.

Free plans have no permanent disk, so the database resets to the sample data when the service restarts. That is fine for a class demo.

## Online boundary payment (Xendit, test mode)

Drivers pay the jeepney owner a fixed **boundary** each working day (₱900 to ₱1,300 in the sample, by seat count). On **Boundary** (`/boundaries`) or the driver's home page, a driver presses **Pay boundary online** and pays on Xendit's checkout with GCash, Maya, QR Ph or a card. Pasada uses **test mode only**: no real money moves.

How it works (`pasada/boundary_payments.py`, `pasada/services/payments.py`):

1. Pasada creates a Xendit invoice on the server (`POST /v2/invoices`) for the boundary amount. The amount comes from the database, never from the browser. The `external_id` looks like `PS-<boundary id>-<random>`.
2. The driver pays on Xendit's checkout page and comes back to `/boundaries/return?ref=…`.
3. Pasada asks Xendit for the invoice (`GET /v2/invoices/<id>`). Only when Xendit says `PAID` or `SETTLED` and the amount matches is the boundary marked paid, with a receipt `BR-YYYYMMDD-XXXXXX`. A wrong amount or a second payment goes to **Online payments to check** for the admin and operator.
4. If the driver closes the tab, **Check payment** on `/boundaries` asks Xendit again.

The webhook (`POST /api/webhooks/xendit`) is optional: Xendit allows one invoice webhook URL per account, so Pasada confirms on return instead and does not need it. If you point the webhook here, set `XENDIT_WEBHOOK_TOKEN`; the token is compared in constant time and Pasada still asks Xendit for the invoice before trusting it.

Set it up:

1. On dashboard.xendit.co, switch to **Test mode**. In **Settings → Developers → API keys**, create a secret key with **Money-in: Write** permission.
2. Put it in `.env` as `XENDIT_SECRET_KEY=xnd_development_…` (locally) or in Render's **Environment** tab (deployed). Never commit it.
3. Restart. `GET /api/payments/online/status` should say `"enabled": true, "mode": "test"`.

Pasada refuses a public key (`xnd_public_…`) and a live key (`xnd_production_…`) and `GET /api/payments/online/status` says why. Without a working test key, the Pay buttons are hidden and drivers are told to pay at the terminal.

On Render's free plan the database resets on every restart and after sleeping, so a payment made before a restart is gone. Make the demo payment after the last restart.

**Proof that it works (live, November 28, 2026)**

A test payment on https://pasada-xn51.onrender.com as `driver01`. Test mode: no real money moved.

1. The driver's unpaid boundary days, with **Pay boundary online** and the test-mode note.

   ![Boundary to pay](docs/screenshots/payment-1-boundary.jpg)

2. Xendit's hosted test checkout for the boundary amount from the database (₱900.00). GCash was chosen, then **Proceed to Pay**.

   ![Xendit test checkout](docs/screenshots/payment-2-xendit-checkout.jpg)

3. Back in Pasada: the server asked Xendit for the invoice, marked the day paid and issued a receipt.

   ![Boundary paid with receipt](docs/screenshots/payment-3-paid.jpg)

4. The Boundary page: Nov 23 is *paid online* with its receipt, and the online payment (GCASH) is listed.

   ![Boundary list and online payments](docs/screenshots/payment-4-boundaries.jpg)

5. The REST API on the live site: `GET /api/payments/online/status` and `GET /api/boundaries?status=paid&limit=1`.

   ![API responses](docs/screenshots/payment-5-api.jpg)

## Maps, routing, booking and live tracking

Passengers book a **jeepney special trip, tricycle, motorcycle taxi or car**, see a fare for each, and watch the vehicle come to them. Drivers accept requests and share their phone's location. The office watches every unit on **Live map**.

Every service here is free and needs **no credit card**:

| Job | Service | Key | Limits we follow |
|---|---|---|---|
| Map | [MapLibre GL JS](https://maplibre.org) + [OpenFreeMap](https://openfreemap.org) tiles (OpenStreetMap data) | none | no limits; attribution is shown on the map |
| Road route, distance, time | [OSRM](https://project-osrm.org) on the FOSSGIS server `routing.openstreetmap.de` | none | at most 1 request per second; Pasada waits between calls and caches routes |
| Road route (optional) | [OpenRouteService](https://openrouteservice.org) at `api.heigit.org` | free key from account.heigit.org | 2,000 routes a day; used first when `ORS_API_KEY` is set |
| Place search | [Nominatim](https://nominatim.org) (OpenStreetMap) | none | 1 request per second, no search-as-you-type, a User-Agent that names the app, results cached; the built-in landmark list is checked first |
| Live tracking | none: the driver's browser (Geolocation API) sends `POST /api/vehicles/me/location` every 4 seconds; the passenger's page asks `GET /api/bookings/<id>` every 3 seconds | | works on Render's free plan; no WebSocket service needed |

If no routing service answers, Pasada uses a straight-line estimate (30% longer than the straight line) and says so on the page.

**Animation.** Map libraries only put a marker where you tell them; a vehicle would jump from one GPS point to the next. `pasada/static/js/rides.js` adds the movement:

- each vehicle type has its own top-down icon (jeepney, tricycle, motorcycle taxi, car) that turns to face the way it is driving;
- between updates the icon glides **along the road**: the server reports how far along the route the vehicle is, and the page moves it smoothly from the last position to the new one;
- the route line draws itself in when a trip is booked, and the part already driven turns grey;
- available vehicles pulse softly on the live map;
- users who turn on "reduce motion" in their device settings get instant moves instead.

**Class demo without driving.** **Demo: let a sample driver accept** gives the ride to the nearest available sample driver and lets the server drive it along the road route `SIMULATION_SPEEDUP` times faster than real time (8× by default). The server works out the position from the time the demo started, so no background job is needed.

**Sample fares** (not official LTFRB, LGU or ride-hailing rates):

| Vehicle | Fare | Longest trip | Seats |
|---|---|---|---|
| Jeepney special trip | ₱300 for the first 5 km, then ₱25 per started km | 80 km | 16 |
| Tricycle | ₱30 for the first km, then ₱10 per started km | 10 km | 3 |
| Motorcycle taxi | ₱50 for the first 2 km, then ₱10 per started km | 40 km | 1 |
| Car | ₱45 + ₱15 per started km + ₱2 per minute | 80 km | 4 |

Settings (all optional): `MAP_STYLE_URL`, `OSRM_URL`, `ORS_API_URL`, `ORS_API_KEY`, `NOMINATIM_URL` (blank turns OpenStreetMap search off), `SIMULATION_SPEEDUP`.

**Live on November 29, 2026** (https://pasada-xn51.onrender.com):

1. Booking: the OSRM road route from Dagupan City Plaza to Calasiao and a sample fare for each vehicle type.

   ![Booking with fares](docs/screenshots/rides-1-book.jpg)

2. Tracking: the tricycle follows the road, turned to face its direction; the part already driven is grey.

   ![Live tracking](docs/screenshots/rides-2-tracking.jpg)

3. Arrived, with the fare to pay in cash.

   ![Arrived](docs/screenshots/rides-3-arrived.jpg)

4. The office's live map: available units pulse; the motorcycle taxi on a ride moves toward Mangaldan.

   ![Live map](docs/screenshots/rides-4-live-map.jpg)

## Security notes

- Passwords hashed with scrypt and a salt per user; never stored or returned in plain text.
- All SQL uses `?` placeholders.
- Roles are checked on the server for every page and endpoint.
- Session cookie is HTTP-only; `SECRET_KEY` comes from the environment.
- After login, the `next` redirect only allows paths on this site.
- A driver's location is shared only while they press **Share my location**, and passengers see it only during their own ride. Location must be inside Pangasinan.
- Xendit keys live only in the environment. Pasada refuses live keys, sets the amount on the server and marks a boundary paid only after Xendit confirms the invoice.
- `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy` headers on every response.

## Contributors

| Name | GitHub | Role |
|---|---|---|
| *Member 1* | @username | Pipeline and tests |
| *Member 2* | @username | Flask pages and API |
| *Member 3* | @username | Design and documentation |

Each member commits from their own GitHub account so the repository's **Contributors** list shows everyone.
