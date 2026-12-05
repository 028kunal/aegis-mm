# Optional container; the dependency-free native source runner is canonical.
FROM python:3.11.9-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY . /app
RUN mkdir -p /app/results && chown -R 10001:10001 /app
USER 10001:10001
CMD ["python", "run.py"]
