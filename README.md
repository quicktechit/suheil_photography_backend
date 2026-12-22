# Running Suhail Django Backend in PyCharm (No Docker)

## 1. Open Project & Create Virtual Environment
1. Extract `suhail_backend_django.zip` and open the `suhail_backend` folder in **PyCharm**.
2. Go to **File → Settings → Project → Python Interpreter → Add Interpreter → Virtualenv** (Python 3.11 or 3.12).

## 2. Install Local Dependencies (PyCharm Terminal)
```bash
pip install -r requirements-local.txt
```
*(Use `requirements.txt` only on your Linux production server for `gunicorn`, `pyvips`, and `insightface`.)*

## 3. Configure `.env` (PostgreSQL + pgvector)
Copy `.env.example` to `.env`:
- **Windows PowerShell**: `copy .env.example .env`
- **macOS / Linux**: `cp .env.example .env`

Update these lines in `.env` for local PyCharm development:
```env
DJANGO_SETTINGS_MODULE=config.settings.dev
DEBUG=True
SECRET_KEY=any-long-local-dev-secret-key
ALLOWED_HOSTS=localhost,127.0.0.1
CORS_ALLOWED_ORIGINS=http://localhost:5173,http://localhost:5174,http://localhost:3000

# Local PostgreSQL 16 (with pgvector installed) OR a free cloud Postgres (e.g. Neon / Supabase)
DATABASE_URL=postgres://postgres:YOUR_PASSWORD@localhost:5432/suhail_db

# No S3/Redis needed for initial local testing:
USE_S3_STORAGE=False
CELERY_TASK_ALWAYS_EAGER=True
```

## 4. Enable `pgvector` in Your Database
Run this SQL once in pgAdmin / DBeaver / `psql` (or Neon/Supabase SQL Editor):
```sql
CREATE EXTENSION IF NOT EXISTS vector;
```

## 5. Migrate, Seed Data & Run Server
```bash
python manage.py makemigrations
python manage.py migrate
python manage.py createsuperuser
python manage.py seed_initial_data
python manage.py runserver 8000
```

## 6. Open in Browser
- **Django Admin Panel**: `http://127.0.0.1:8000/admin/`
- **Swagger API Docs**: `http://127.0.0.1:8000/api/docs/`
- **Events API**: `http://127.0.0.1:8000/api/v1/events/`

## Optional: Run Async Celery Workers Locally (No Docker)
If you want real background workers locally, install **Redis** (or Memurai on Windows) and set `CELERY_TASK_ALWAYS_EAGER=False` in `.env`, then run in separate PyCharm Terminal tabs:
```bash
celery -A config worker -Q media_fast,maintenance --pool=solo -l info
celery -A config worker -Q face_index --pool=solo -l info
celery -A config worker -Q notifications --pool=solo -l info
```
*(Use `--pool=solo` on Windows.)*
