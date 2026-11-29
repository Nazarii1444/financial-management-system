# FinanceHub — Financial Management System

**[Українська](#українська) · [English](#english)**

Веб-платформа для ведення особистих і спільних фінансів з інтерактивною аналітикою як інструмент підтримки прийняття рішень.
A web platform for personal and shared finances with interactive analytics, built as a decision-support tool.

**Демо / Live demo:** https://financehub-y7al.onrender.com · **API:** https://financehub-api-2uwh.onrender.com/docs

---

<a id="українська"></a>

# 🇺🇦 Українська

## Зміст

- [Можливості](#можливості)
- [Технології](#технології)
- [Архітектура](#архітектура)
- [Структура репозиторію](#структура-репозиторію)
- [Швидкий старт (Docker)](#швидкий-старт-docker)
- [Локальна розробка без Docker](#локальна-розробка-без-docker)
- [Налаштування (змінні середовища)](#налаштування-змінні-середовища)
- [Міграції бази даних](#міграції-бази-даних)
- [Тестування](#тестування)
- [Розгортання (Render + Neon)](#розгортання-render--neon)
- [Документація](#документація)

## Можливості

| Група | Що вміє |
| --- | --- |
| **Безпека** | JWT (access + refresh), 2FA через TOTP, вхід через Google і GitHub (OAuth2), passkeys (WebAuthn), перевірка складності пароля (zxcvbn) та витоків (HIBP), історія входів і подій безпеки, відновлення пароля через e-mail |
| **Операції** | Доходи, витрати, перекази з категоріями, тегами й нотатками; регулярні транзакції; шаблони частих витрат; імпорт банківських виписок; мультивалютність (курси НБУ щогодини); кошик із відновленням (автоочищення через 30 днів) |
| **Планування** | Особисті, сімейні та бізнес-бюджети з ролями (власник / редагування / перегляд) і лімітами по категоріях; фінансові цілі-«банки» з поповненням і зняттям |
| **Аналітика** | 7 типів звітів: огляд балансу, місячні й річні тренди, порівняння періодів, розподіл за категоріями й тегами, виконання бюджету; калькулятор Safe-to-Spend (скільки можна витратити сьогодні) |
| **Чеки (OCR)** | Фото або PDF чека перетворюється на транзакцію: OpenCV-обробка зображення → Tesseract (укр + англ) → розбір полів → автокатегоризація; також читаються QR-коди фіскальних чеків |
| **Інтеграції та експорт** | Експорт регулярних платежів у календар (підписка iCalendar або пряма синхронізація з Google Calendar API); CSV і PDF-звіти; e-mail-нагадування про платежі й перевищення бюджету |
| **Інтерфейс** | Повна підтримка української та англійської, пошук транзакцій, стійкий до помилок, і фільтри за типом, сумою, валютою, категорією, періодом і наявністю чека |

## Технології

| Шар | Стек |
| --- | --- |
| Backend | Python 3.12, FastAPI, SQLAlchemy 2.x (async) + asyncpg, Alembic, Pydantic 2 |
| База даних | PostgreSQL 16 (локально в Docker, у продакшені — Neon) |
| Frontend | React 18, TypeScript, Vite 6, Tailwind CSS 4, React Router 7, Recharts, Radix UI / MUI |
| OCR | Tesseract (`tesseract-ocr-ukr`), OpenCV, Pillow, pdfplumber, zxing-cpp |
| Безпека | PyJWT, pyotp, Authlib, webauthn, zxcvbn, cryptography (Fernet) |
| Звіти | fpdf2, openpyxl |
| Інфраструктура | Docker Compose, nginx, Render, Brevo (e-mail) |
| Тестування | pytest, Locust (навантажувальні тести) |

## Архітектура

```mermaid
flowchart LR
    U[Браузер] -->|HTTPS| N["nginx / Render static<br/>React SPA"]
    N -->|"/api/*"| B[FastAPI backend]
    B -->|SQLAlchemy async| DB[(PostgreSQL)]
    B --> NBU[API НБУ<br/>курси валют]
    B --> OAUTH[Google / GitHub OAuth]
    B --> GCAL[Google Calendar API]
    B --> MAIL[Brevo / SMTP]
    B --> OCR[Tesseract + OpenCV]
```

**Один origin.** Браузер звертається лише до фронтенду. nginx (локально) або правило rewrite на Render (у продакшені) проксіює `/api/*` на бекенд. Тому CORS не потрібен, а cookie й токени працюють без додаткових налаштувань.

**Модульний бекенд.** Кожна функціональна область — окремий пакет у `backend/src/` зі своїм роутером, Pydantic-схемами та сервісами. Модулі підключаються в `src/app.py` під префіксом `/api/...`:

| Префікс | Модуль |
| --- | --- |
| `/api/auth`, `/api/2fa`, `/api/passkeys`, `/api/security`, `/api/users` | автентифікація, 2FA, passkeys, події безпеки, користувачі |
| `/api/auth/google`, `/api/auth/github` | OAuth-вхід |
| `/api/transactions` (+ `/recurring`, `/import`, `/trash`) | транзакції, регулярні платежі, імпорт, кошик |
| `/api/templates` | шаблони транзакцій |
| `/api/currencies` | валюти й курси |
| `/api/budgets`, `/api/goals` | бюджети та цілі |
| `/api/analytics` | звіти й Safe-to-Spend |
| `/api/files` | чеки та OCR |
| `/api/calendar`, `/api/exports` | експорт у календар, CSV/PDF |
| `/api/settings` | налаштування користувача й сповіщень |
| `/health` | перевірка стану сервісу |

**Фонові задачі.** Під час старту застосунку реєструються періодичні задачі (`fastapi-utilities`, `repeat_every`): оновлення курсів НБУ, проведення регулярних транзакцій, очищення кошика та сповіщення (нагадування, перевищення бюджету, місячний підсумок). Сповіщення надсилаються не більше одного разу, навіть якщо працює кілька воркерів.

**Фронтенд.** SPA на React. Увесь HTTP-шар (токени, автооновлення access-токена, ендпоінти) зосереджено в `src/app/lib/api.ts`, типи відповідей — у `src/app/types/api.ts`, тексти інтерфейсу обома мовами — у `src/app/i18n/translations.ts`.

## Структура репозиторію

```
.
├── backend/
│   ├── src/                  # FastAPI-застосунок
│   │   ├── app.py            # точка входу, підключення роутерів і фонових задач
│   │   ├── config.py         # налаштування зі змінних середовища
│   │   ├── models.py         # SQLAlchemy-моделі
│   │   ├── auth/ two_fa/ security/ google_oauth/ github_oauth/ users/
│   │   ├── transactions/ templates/ currencies/
│   │   ├── budgets/ goals/ analytics/
│   │   ├── files/            # чеки, OCR
│   │   ├── calendar_export/ exports/ notifications/ settings/ health/
│   ├── alembic/              # міграції БД
│   ├── scripts/              # migrate, init_db, seed, оцінка OCR, SUS
│   ├── tests/                # pytest
│   ├── loadtest/             # Locust-сценарії та результати
│   ├── Dockerfile
│   └── docker-entrypoint.sh  # міграції → (демо-дані) → uvicorn
├── frontend/
│   ├── src/app/              # сторінки, компоненти, контексти, API-клієнт, i18n
│   ├── nginx.conf            # роздача SPA + проксі /api
│   └── Dockerfile
├── docs/                     # DEPLOY_RENDER.md, INTEGRATION_GAPS.md
├── docker-compose.yml        # локальний стек: db + backend + frontend
├── render.yaml               # Render Blueprint для продакшену
└── .env.example              # змінні для docker-compose
```

## Швидкий старт (Docker)

Потрібен лише [Docker Desktop](https://www.docker.com/products/docker-desktop/).

```bash
git clone https://github.com/Nazarii1444/financial-management-system.git
cd financial-management-system
docker compose up --build
```

| Сервіс | Адреса |
| --- | --- |
| Застосунок | http://localhost:5173 |
| API / Swagger | http://localhost:8000/docs |
| Health-check | http://localhost:8000/health/ |

Під час першого старту бекенд застосовує міграції й заповнює БД демо-даними.
**Демо-вхід:** `alice@example.com` / `password123` (так само працюють `bob@`, `carol@`, `david@` … `james@example.com`).

Корисні команди:

```bash
docker compose up -d --build     # запуск у фоні
docker compose logs -f backend   # логи бекенду (тут же коди відновлення пароля при EMAIL_BACKEND=console)
docker compose down              # зупинити (дані зберігаються у volume)
docker compose down -v           # зупинити й видалити БД та завантажені файли
```

## Локальна розробка без Docker

Потрібні Python 3.12, Node.js 20+, PostgreSQL 16 і (для OCR) [Tesseract](https://github.com/tesseract-ocr/tesseract) з українським мовним пакетом.

**1. Бекенд**

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp src/.env.example src/.env       # вкажіть параметри своєї PostgreSQL
python -m scripts.migrate          # створює / оновлює схему через Alembic
python -m scripts.seed             # демо-дані (пароль усіх користувачів: password123)
uvicorn src.app:app --reload --port 8000
```

Немає локальної PostgreSQL? Підніміть її в Docker:

```bash
docker run -d --name fms-postgres -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=financialdb -p 5434:5432 postgres:16
# і в src/.env: DB_PORT=5434
```

**2. Фронтенд**

```bash
cd frontend
npm install
npm run dev                        # http://localhost:5173, /api проксіюється на :8000
```

Якщо бекенд працює на іншій адресі, скопіюйте `frontend/.env.example` у `frontend/.env` і змініть `VITE_BACKEND_URL`.

| Команда | Опис |
| --- | --- |
| `npm run dev` | dev-сервер Vite |
| `npm run build` | production-збірка у `dist/` |
| `npm run preview` | перегляд зібраної версії |
| `npm run typecheck` | перевірка типів TypeScript |

## Налаштування (змінні середовища)

Для Docker скопіюйте `.env.example` у `.env` у корені проєкту; для локального бекенду — `backend/src/.env.example` у `backend/src/.env`.

| Змінна | Призначення |
| --- | --- |
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `DB_HOST`, `DB_PORT`, `DB_NAME` | підключення до PostgreSQL |
| `DATABASE_URL` | повний рядок підключення (має пріоритет над `DB_*`, використовується на Render/Neon) |
| `APP_ENV` | `development` або `production` (у продакшені застосунок не стартує з короткими/шаблонними секретами й вимикає `/api/dev`) |
| `SECRET_KEY`, `SESSION_SECRET` | підпис JWT і OAuth-сесії; згенерувати: `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `ACCESS_TOKEN_EXPIRE_MINUTES`, `REFRESH_TOKEN_EXPIRE_DAYS` | час життя токенів |
| `FRONTEND_URL`, `PUBLIC_API_URL` | адреси фронтенду й публічного API (OAuth-редиректи, посилання на календар) |
| `WEBAUTHN_RP_ID` | домен для passkeys без схеми й порту |
| `GOOGLE_CLIENT_ID/SECRET`, `GITHUB_CLIENT_ID/SECRET` | OAuth-вхід і синхронізація з Google Calendar (необов'язково) |
| `EMAIL_BACKEND` | `console` (лист у лог), `brevo` або `smtp` |
| `EMAIL_FROM`, `BREVO_API_KEY`, `SMTP_*` | параметри пошти |
| `FILE_STORAGE`, `MAX_RECEIPTS_PER_USER` | де зберігати чеки (`database` — у PostgreSQL) і їхній ліміт |
| `SEED_DATA` | `true` — заповнити БД демо-даними під час старту контейнера |
| `NOTIFICATIONS_ENABLED` | увімкнути планувальник сповіщень |

## Міграції бази даних

Схема керується Alembic (`backend/alembic/versions/`). Контейнер бекенду під час кожного старту виконує `python -m scripts.migrate`, який:

- для нової або вже мігрованої БД виконує `alembic upgrade head`;
- для старої БД, створеної раніше через `scripts/init_db`, позначає її відповідною ревізією і доводить до актуальної.

Нова міграція після зміни моделей:

```bash
cd backend
alembic revision --autogenerate -m "опис змін"
alembic upgrade head
```

## Тестування

**Модульні тести** (понад 370 тестів: OCR чеків, безпека, passkeys, експорт, календар, сповіщення, Safe-to-Spend). База даних для них не потрібна.

```bash
cd backend
pip install pytest
pytest
```

**Навантажувальні тести (Locust)** — див. [`backend/loadtest/README.md`](backend/loadtest/README.md):

```bash
cd backend
pip install -r requirements-loadtest.txt
```

## Розгортання (Render + Neon)

Продакшен описано в [`render.yaml`](render.yaml) (Render Blueprint):

- **financehub-api** — бекенд у Docker-контейнері (безкоштовний тариф);
- **financehub** — статичний сайт із зібраним SPA і правилом rewrite `/api/*` → бекенд;
- **PostgreSQL** — Neon (передається через `DATABASE_URL`);
- **e-mail** — Brevo HTTPS API (безкоштовний тариф Render блокує SMTP).

Покрокова інструкція — [`docs/DEPLOY_RENDER.md`](docs/DEPLOY_RENDER.md).

> На безкоштовному тарифі Render сервіс «засинає» після простою, тому перший запит може тривати 30–60 с.

## Документація

- [`backend/docs/architecture.md`](backend/docs/architecture.md) — архітектура бекенду
- [`backend/docs/db_desc.md`](backend/docs/db_desc.md) — опис бази даних
- [`docs/DEPLOY_RENDER.md`](docs/DEPLOY_RENDER.md) — розгортання
- [`docs/INTEGRATION_GAPS.md`](docs/INTEGRATION_GAPS.md) — що ще не реалізовано
- [`backend/loadtest/README.md`](backend/loadtest/README.md) — навантажувальне тестування

## Автори

Боровець Р. Н., Процьків Н. П. — ЛНУ імені Івана Франка, факультет прикладної математики та інформатики, кафедра програмування.
Керівник: доцент Гошко Б. М.

---

<a id="english"></a>

# 🇬🇧 English

## Contents

- [Features](#features)
- [Tech stack](#tech-stack)
- [Architecture](#architecture)
- [Repository layout](#repository-layout)
- [Quick start (Docker)](#quick-start-docker)
- [Local development without Docker](#local-development-without-docker)
- [Configuration (environment variables)](#configuration-environment-variables)
- [Database migrations](#database-migrations)
- [Testing](#testing)
- [Deployment (Render + Neon)](#deployment-render--neon)
- [Documentation](#documentation)

## Features

| Area | What it does |
| --- | --- |
| **Security** | JWT (access + refresh), TOTP two-factor auth, Google and GitHub sign-in (OAuth2), passkeys (WebAuthn), password strength (zxcvbn) and breach (HIBP) checks, sign-in and security event history, password reset by e-mail |
| **Operations** | Income, expenses and transfers with categories, tags and notes; recurring transactions; templates for frequent expenses; bank statement import; multi-currency (hourly NBU rates); trash with restore (auto-purged after 30 days) |
| **Planning** | Personal, family and business budgets with roles (owner / editor / viewer) and per-category limits; savings goals with deposits and withdrawals |
| **Analytics** | 7 report types: balance overview, monthly and yearly trends, period comparison, breakdown by category and tag, budget performance; Safe-to-Spend calculator (how much you can spend today) |
| **Receipts (OCR)** | A receipt photo or PDF becomes a transaction: OpenCV preprocessing → Tesseract (Ukrainian + English) → field parsing → auto-categorisation; fiscal receipt QR codes are read too |
| **Integrations & export** | Recurring payments to a calendar (iCalendar subscription or direct Google Calendar API sync); CSV and PDF reports; e-mail reminders for payments and budget overruns |
| **UI** | Full Ukrainian and English localisation, typo-tolerant transaction search, filters by type, amount, currency, category, period and attached receipt |

## Tech stack

| Layer | Stack |
| --- | --- |
| Backend | Python 3.12, FastAPI, SQLAlchemy 2.x (async) + asyncpg, Alembic, Pydantic 2 |
| Database | PostgreSQL 16 (Docker locally, Neon in production) |
| Frontend | React 18, TypeScript, Vite 6, Tailwind CSS 4, React Router 7, Recharts, Radix UI / MUI |
| OCR | Tesseract (`tesseract-ocr-ukr`), OpenCV, Pillow, pdfplumber, zxing-cpp |
| Security | PyJWT, pyotp, Authlib, webauthn, zxcvbn, cryptography (Fernet) |
| Reports | fpdf2, openpyxl |
| Infrastructure | Docker Compose, nginx, Render, Brevo (e-mail) |
| Testing | pytest, Locust (load testing) |

## Architecture

```mermaid
flowchart LR
    U[Browser] -->|HTTPS| N["nginx / Render static<br/>React SPA"]
    N -->|"/api/*"| B[FastAPI backend]
    B -->|async SQLAlchemy| DB[(PostgreSQL)]
    B --> NBU[NBU API<br/>exchange rates]
    B --> OAUTH[Google / GitHub OAuth]
    B --> GCAL[Google Calendar API]
    B --> MAIL[Brevo / SMTP]
    B --> OCR[Tesseract + OpenCV]
```

**Single origin.** The browser only talks to the frontend. nginx (locally) or a Render rewrite rule (in production) proxies `/api/*` to the backend, so no CORS setup is needed and cookies and tokens just work.

**Modular backend.** Each feature area is its own package in `backend/src/` with a router, Pydantic schemas and services. Modules are mounted in `src/app.py` under `/api/...`:

| Prefix | Module |
| --- | --- |
| `/api/auth`, `/api/2fa`, `/api/passkeys`, `/api/security`, `/api/users` | authentication, 2FA, passkeys, security events, users |
| `/api/auth/google`, `/api/auth/github` | OAuth sign-in |
| `/api/transactions` (+ `/recurring`, `/import`, `/trash`) | transactions, recurring payments, import, trash |
| `/api/templates` | transaction templates |
| `/api/currencies` | currencies and rates |
| `/api/budgets`, `/api/goals` | budgets and goals |
| `/api/analytics` | reports and Safe-to-Spend |
| `/api/files` | receipts and OCR |
| `/api/calendar`, `/api/exports` | calendar export, CSV/PDF |
| `/api/settings` | user and notification settings |
| `/health` | service health check |

**Background jobs.** On startup the app registers periodic jobs (`fastapi-utilities`, `repeat_every`): NBU rate refresh, posting recurring transactions, trash cleanup, and notifications (reminders, budget overruns, monthly summary). Each notification is sent at most once, even with several workers.

**Frontend.** A React SPA. The whole HTTP layer (tokens, automatic access-token refresh, endpoints) lives in `src/app/lib/api.ts`, response types in `src/app/types/api.ts`, and all UI strings in both languages in `src/app/i18n/translations.ts`.

## Repository layout

```
.
├── backend/
│   ├── src/                  # FastAPI application
│   │   ├── app.py            # entry point: routers and background jobs
│   │   ├── config.py         # settings from environment variables
│   │   ├── models.py         # SQLAlchemy models
│   │   ├── auth/ two_fa/ security/ google_oauth/ github_oauth/ users/
│   │   ├── transactions/ templates/ currencies/
│   │   ├── budgets/ goals/ analytics/
│   │   ├── files/            # receipts, OCR
│   │   ├── calendar_export/ exports/ notifications/ settings/ health/
│   ├── alembic/              # DB migrations
│   ├── scripts/              # migrate, init_db, seed, OCR evaluation, SUS
│   ├── tests/                # pytest
│   ├── loadtest/             # Locust scenarios and results
│   ├── Dockerfile
│   └── docker-entrypoint.sh  # migrations → (demo data) → uvicorn
├── frontend/
│   ├── src/app/              # pages, components, contexts, API client, i18n
│   ├── nginx.conf            # serves the SPA + proxies /api
│   └── Dockerfile
├── docs/                     # DEPLOY_RENDER.md, INTEGRATION_GAPS.md
├── docker-compose.yml        # local stack: db + backend + frontend
├── render.yaml               # Render Blueprint for production
└── .env.example              # docker-compose variables
```

## Quick start (Docker)

All you need is [Docker Desktop](https://www.docker.com/products/docker-desktop/).

```bash
git clone https://github.com/Nazarii1444/financial-management-system.git
cd financial-management-system
docker compose up --build
```

| Service | URL |
| --- | --- |
| App | http://localhost:5173 |
| API / Swagger | http://localhost:8000/docs |
| Health check | http://localhost:8000/health/ |

On first start the backend applies migrations and fills the database with demo data.
**Demo login:** `alice@example.com` / `password123` (`bob@`, `carol@`, `david@` … `james@example.com` work too).

Useful commands:

```bash
docker compose up -d --build     # run in the background
docker compose logs -f backend   # backend logs (password-reset codes show up here with EMAIL_BACKEND=console)
docker compose down              # stop (data is kept in a volume)
docker compose down -v           # stop and delete the database and uploaded files
```

## Local development without Docker

You need Python 3.12, Node.js 20+, PostgreSQL 16 and (for OCR) [Tesseract](https://github.com/tesseract-ocr/tesseract) with the Ukrainian language pack.

**1. Backend**

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp src/.env.example src/.env       # set your PostgreSQL connection
python -m scripts.migrate          # creates / upgrades the schema via Alembic
python -m scripts.seed             # demo data (every user's password: password123)
uvicorn src.app:app --reload --port 8000
```

No local PostgreSQL? Run it in Docker:

```bash
docker run -d --name fms-postgres -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=financialdb -p 5434:5432 postgres:16
# and in src/.env: DB_PORT=5434
```

**2. Frontend**

```bash
cd frontend
npm install
npm run dev                        # http://localhost:5173, /api is proxied to :8000
```

If the backend runs elsewhere, copy `frontend/.env.example` to `frontend/.env` and change `VITE_BACKEND_URL`.

| Command | Description |
| --- | --- |
| `npm run dev` | Vite dev server |
| `npm run build` | production build into `dist/` |
| `npm run preview` | preview the built app |
| `npm run typecheck` | TypeScript type check |

## Configuration (environment variables)

For Docker, copy `.env.example` to `.env` in the project root; for a local backend, copy `backend/src/.env.example` to `backend/src/.env`.

| Variable | Purpose |
| --- | --- |
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `DB_HOST`, `DB_PORT`, `DB_NAME` | PostgreSQL connection |
| `DATABASE_URL` | full connection string (overrides `DB_*`; used on Render/Neon) |
| `APP_ENV` | `development` or `production` (production refuses short/placeholder secrets and disables `/api/dev`) |
| `SECRET_KEY`, `SESSION_SECRET` | JWT and OAuth session signing; generate with `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `ACCESS_TOKEN_EXPIRE_MINUTES`, `REFRESH_TOKEN_EXPIRE_DAYS` | token lifetimes |
| `FRONTEND_URL`, `PUBLIC_API_URL` | frontend and public API URLs (OAuth redirects, calendar links) |
| `WEBAUTHN_RP_ID` | passkey domain, without scheme or port |
| `GOOGLE_CLIENT_ID/SECRET`, `GITHUB_CLIENT_ID/SECRET` | OAuth sign-in and Google Calendar sync (optional) |
| `EMAIL_BACKEND` | `console` (log only), `brevo` or `smtp` |
| `EMAIL_FROM`, `BREVO_API_KEY`, `SMTP_*` | mail settings |
| `FILE_STORAGE`, `MAX_RECEIPTS_PER_USER` | where receipts are stored (`database` = in PostgreSQL) and their limit |
| `SEED_DATA` | `true` fills the DB with demo data when the container starts |
| `NOTIFICATIONS_ENABLED` | enable the notification scheduler |

## Database migrations

The schema is managed by Alembic (`backend/alembic/versions/`). On every start the backend container runs `python -m scripts.migrate`, which:

- runs `alembic upgrade head` on a new or already-migrated database;
- stamps an older database created by `scripts/init_db` with the matching revision, then upgrades it.

Creating a migration after changing the models:

```bash
cd backend
alembic revision --autogenerate -m "describe the change"
alembic upgrade head
```

## Testing

**Unit tests** (370+ tests: receipt OCR, security, passkeys, exports, calendar, notifications, Safe-to-Spend). No database required.

```bash
cd backend
pip install pytest
pytest
```

**Load tests (Locust)**: see [`backend/loadtest/README.md`](backend/loadtest/README.md).

```bash
cd backend
pip install -r requirements-loadtest.txt
```

## Deployment (Render + Neon)

Production is described in [`render.yaml`](render.yaml) (a Render Blueprint):

- **financehub-api**: the backend as a Docker container (free tier);
- **financehub**: a static site with the built SPA and a `/api/*` → backend rewrite;
- **PostgreSQL**: Neon (passed in as `DATABASE_URL`);
- **e-mail**: Brevo HTTPS API (Render's free tier blocks SMTP).

Step-by-step guide: [`docs/DEPLOY_RENDER.md`](docs/DEPLOY_RENDER.md).

> On Render's free tier the service sleeps when idle, so the first request can take 30–60 s.

## Documentation

- [`backend/docs/architecture.md`](backend/docs/architecture.md): backend architecture
- [`backend/docs/db_desc.md`](backend/docs/db_desc.md): database description
- [`docs/DEPLOY_RENDER.md`](docs/DEPLOY_RENDER.md): deployment
- [`docs/INTEGRATION_GAPS.md`](docs/INTEGRATION_GAPS.md): what is not implemented yet
- [`backend/loadtest/README.md`](backend/loadtest/README.md): load testing

## Authors

R. N. Borovets, N. P. Protskiv — Ivan Franko National University of Lviv, Faculty of Applied Mathematics and Informatics, Department of Programming.
Supervisor: Assoc. Prof. B. M. Hoshko.
