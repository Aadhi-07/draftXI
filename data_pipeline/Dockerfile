FROM python:3.12-slim

WORKDIR /workspace

COPY data_pipeline/pyproject.toml /workspace/data_pipeline/pyproject.toml
RUN pip install --no-cache-dir -e "/workspace/data_pipeline[dev]"

COPY backend/app/config /workspace/backend/app/config
COPY data_pipeline /workspace/data_pipeline

WORKDIR /workspace/data_pipeline
