FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/data

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY pkp_ticket_hunter ./pkp_ticket_hunter

RUN useradd --create-home hunter && mkdir -p /data && chown hunter /data
USER hunter
VOLUME ["/data"]

CMD ["python", "-m", "pkp_ticket_hunter"]
