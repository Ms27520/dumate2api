FROM python:3.11-slim

WORKDIR /app

COPY main.py /app/
COPY .env.example /app/

ENV PYTHONUNBUFFERED=1 \
    PORT=8792 \
    DUMATE_AUTO_LAUNCH=false

EXPOSE 8792

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8792/health')" || exit 1

CMD ["python3", "main.py"]
