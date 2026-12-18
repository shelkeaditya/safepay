FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY app.py .
RUN useradd -r -u 10001 app
USER 10001
EXPOSE 8000
# One process per container: keeps Prometheus metrics correct; scale with replicas, not workers.
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
