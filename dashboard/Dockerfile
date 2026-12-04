# Build from the repo root:  docker compose build dashboard   (context: ., dockerfile: dashboard/Dockerfile)
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
# CPU-only torch first: the default wheel pulls ~2 GB of CUDA libraries
RUN pip install --no-cache-dir torch torchvision --index-url https://download.pytorch.org/whl/cpu
COPY dashboard/requirements.txt requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY cv_module/ cv_module/
COPY contracts/ contracts/
COPY configs/ configs/
COPY dashboard/ ./
ENV CV_ROOT=/app PYTHONUNBUFFERED=1
EXPOSE 9000
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "9000"]