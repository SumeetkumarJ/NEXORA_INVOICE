.PHONY: install migrations migrate run test test-unit lint fmt check seed reconcile css vendor docker-up

PY ?= python

install:
	$(PY) -m pip install -r requirements-dev.txt

# Generate migrations for changed models across all installed project apps.
migrations:
	$(PY) manage.py makemigrations
	$(PY) manage.py makemigrations --check --dry-run

migrate:
	$(PY) manage.py migrate

run:
	$(PY) manage.py runserver

check:
	$(PY) manage.py check
	$(PY) tools/static_check.py
	$(PY) tools/orm_check.py

test:
	$(PY) -m pytest --cov=apps --cov-report=term-missing

test-unit:
	$(PY) -m pytest tests/unit -q

lint:
	ruff check .

fmt:
	ruff check . --fix && black .

seed:
	$(PY) manage.py seed_demo

reconcile:
	$(PY) manage.py reconcile_balances

# Build local Tailwind CSS (needs the standalone CLI: https://github.com/tailwindlabs/tailwindcss/releases)
css:
	tailwindcss -c tailwind.config.js -i static/css/input.css -o static/css/tailwind.css --minify

# Download browser libraries so NEXORA_USE_CDN=false works offline.
vendor:
	mkdir -p static/vendor
	curl -sSL https://unpkg.com/htmx.org@2.0.4/dist/htmx.min.js -o static/vendor/htmx.min.js
	curl -sSL https://cdn.jsdelivr.net/npm/alpinejs@3.14.8/dist/cdn.min.js -o static/vendor/alpine.min.js
	curl -sSL https://cdn.jsdelivr.net/npm/chart.js@4.4.6/dist/chart.umd.min.js -o static/vendor/chart.umd.min.js

docker-up:
	docker compose up --build
