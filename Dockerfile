FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1

# Pango & friends are only needed for WeasyPrint PDF output.
RUN apt-get update && apt-get install -y --no-install-recommends \
      libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz0b libffi8 shared-mime-info fonts-dejavu-core curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt requirements-pdf.txt ./
RUN pip install -r requirements.txt -r requirements-pdf.txt

COPY . .
RUN chmod +x docker-entrypoint.sh
RUN useradd --create-home --uid 1001 nexora && chown -R nexora /app
USER nexora

ENV DJANGO_SETTINGS_MODULE=config.settings.prod
RUN SECRET_KEY=build-time-only-not-used python manage.py collectstatic --noinput || true

EXPOSE 8000
ENTRYPOINT ["/app/docker-entrypoint.sh"]
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", "--access-logfile", "-"]
