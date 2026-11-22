FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml .
COPY app ./app

RUN pip install --no-cache-dir .

EXPOSE 5001 5002 5003 5004 5050
