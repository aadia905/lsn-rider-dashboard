FROM python:3.13.18-slim-trixie

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    FLASK_APP=app \
    FLASK_DEBUG=0

WORKDIR /srv
COPY requirements.txt .
RUN pip install --require-hashes -r requirements.txt

COPY app ./app
COPY migrations ./migrations
COPY data ./data

RUN useradd --system --no-create-home --uid 10001 app
USER 10001
EXPOSE 8000

# shortcut: migrating on start is fine for one container; with several replicas run
# `flask db upgrade` once as a separate job before rolling out instead.
CMD ["sh", "-c", "flask db upgrade && flask ensure-super-operator && exec gunicorn --no-control-socket --bind 0.0.0.0:8000 --workers 1 --threads 4 --access-logfile - 'app:create_app()'"]
