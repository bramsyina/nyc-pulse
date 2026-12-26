# One image for both programs: the website (default command) and the
# fetcher (docker compose runs it with "python -m nyc_pulse.fetcher").
FROM python:3.15-slim

# Don't write .pyc files, and print logs straight away instead of buffering.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000

WORKDIR /app

# Install dependencies first: this layer is cached until requirements.txt changes.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY nyc_pulse ./nyc_pulse

# Run as an ordinary user, not root. data/ is only used if no DATABASE_URL is set.
RUN useradd --create-home --uid 1000 app && mkdir data && chown app data
USER app

EXPOSE 8000
# One worker process with 8 threads: the rate limiter keeps its counts in
# memory, and with one process every request sees the same counts.
# Many hosts tell the app which port to use through $PORT, hence "sh -c".
CMD ["sh", "-c", "exec gunicorn --bind 0.0.0.0:${PORT} --workers 1 --threads 8 --timeout 60 'nyc_pulse.web:create_app()'"]
