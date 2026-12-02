# ZIVOC Doors

ZIVOC Doors is an internal business application for a doors business. It covers customers, CRM and leads, quotations and orders, commission and wallet, delivery and vehicle management, stock and product catalogue, receipts and invoices, payables, HR and salary, approvals, and ERP / POS integration, with role-based access.

## Technology stack

- Python 3 with Flask (server-rendered Jinja2 templates)
- MariaDB / MySQL (accessed with PyMySQL)
- bcrypt for password hashing, python-dotenv for configuration, requests for ERP calls, reportlab for PDFs
- Plain CSS and JavaScript assets served from `zivoc/assets`
- Waitress as the production WSGI server

## Project structure

```
app.py               Entry point (exposes `app = create_app()`)
requirements.txt     Python dependencies
.env.example         Template of configuration keys (copy to .env)
zivoc/               Application package
  config.py          Reads settings from environment / .env
  db.py, schema.py   Database access and schema upgrade logic
  views.py, actions.py, helpers.py, core.py   Pages, form actions and shared helpers
  customers.py, leads.py, leadcrm.py, quotations.py, erporders.py, erpsales.py, ...
  commission.py, delivery.py, vehicles.py, stocks.py, salary.py, hr.py, ...
  sessions.py, permissions.py, uploads.py     Sessions, roles and uploads
  templates/         Jinja2 templates
  assets/            CSS, JavaScript, images
storage/             Runtime uploads and session files (NOT in Git)
```

## Installation

1. Create and activate a virtual environment:

   ```
   python -m venv .venv
   # Windows PowerShell:  .venv\Scripts\Activate.ps1
   # Linux / macOS:       source .venv/bin/activate
   ```

2. Install dependencies:

   ```
   pip install -r requirements.txt
   ```

3. Create your configuration file:

   ```
   cp .env.example .env      # Windows: copy .env.example .env
   ```

   Open `.env` and fill in your own values. Never commit `.env`.

## Configuration (`.env`)

All settings are read from `.env` (see `.env.example` for the full list of keys). The main groups are:

- `ZIVOC_DB_*`: MariaDB host, port, database name, user and password
- `ZIVOC_POS_DB_*`: optional POS database connection
- `ZIVOC_ERP_*`, `ZIVOC_POS_ERP_TOKEN`, `ZIVOC_IMPORT_TOKEN`: ERP / POS integration settings and tokens
- `ZIVOC_COMPANY_*`: company details shown on documents
- `ZIVOC_INSTALL_ENABLED`, `ZIVOC_INSTALL_KEY`: control the installer page (keep disabled after setup)
- `ZIVOC_COOKIE_SECURE`, `ZIVOC_TRUST_PROXY`, `ZIVOC_TIMEZONE`
- `ZIVOC_STORAGE_DIR` (optional): where uploads and sessions are stored; defaults to `./storage`

## Database setup (MariaDB)

1. Install MariaDB and create an empty database and a dedicated user with access to it.
2. Put the database name, user and password in `.env` (`ZIVOC_DB_*`).
3. Create the application tables and administrator account with the built-in installer. Set `ZIVOC_INSTALL_ENABLED=1` and a private `ZIVOC_INSTALL_KEY` in `.env`, start the app, and open the install page. The installer supports upgrading an existing database without deleting records.
4. After setup, set `ZIVOC_INSTALL_ENABLED=0` and restart the app.

The administrator password is generated and shown once at install; you must change it at first sign-in. Do not use a shared or production database for local experiments.

## Running

Local development:

```
python app.py
```

This listens on `127.0.0.1:5000` (override with the `HOST` and `PORT` environment variables).

Production (Waitress, usually behind a reverse proxy such as Nginx):

```
waitress-serve --listen=127.0.0.1:5000 --threads=8 app:app
```

## Security notes

- Never commit `.env`, tokens, passwords, database dumps, uploads or session files. `.gitignore` excludes `.env`, `storage/`, virtual environments, caches, keys and dumps.
- Keep `.env` readable only by the account that runs the application.
- Set `ZIVOC_COOKIE_SECURE` appropriately and serve the app over HTTPS in production.
- Disable the installer (`ZIVOC_INSTALL_ENABLED=0`) once setup is complete.
- Employee passwords are generated randomly and must be changed at first sign-in.
- If a secret is ever exposed, rotate it immediately.