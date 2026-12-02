FROM python:3.12-slim-bookworm

WORKDIR /app

COPY requirements.lock.txt requirements.txt ./
RUN pip install --no-cache-dir -r requirements.lock.txt

COPY . .
RUN mkdir -p /app/evidence \
    && useradd --create-home --uid 10001 doseproof \
    && chown -R doseproof:doseproof /app

USER doseproof

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=10000 \
    MVP_PUBLIC_DEMO=1 \
    MVP_DATABASE=/tmp/doseproof.db \
    MVP_BIND_HOST=127.0.0.1

EXPOSE 10000

CMD ["python", "-m", "monitor.public_app"]
