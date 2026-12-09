# Analyzer: the heavy part (YOLO + OpenCV). Build context = repo root:  docker compose build analyzer
FROM python:3.11-slim
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
RUN pip install --no-cache-dir torch torchvision --index-url https://download.pytorch.org/whl/cpu \
 && pip install --no-cache-dir ultralytics lap numpy jsonschema
# Bake the model in so the demo never needs internet.
ENV YOLO_CONFIG_DIR=/tmp/yolo
RUN python -c "from ultralytics import YOLO; YOLO('yolov8n.pt')"
COPY contracts ./contracts
COPY cv_module ./cv_module
COPY configs ./configs
COPY analyzer/worker.py ./worker.py
RUN useradd --system --uid 10001 app && mkdir /observe /inbox && chown app /observe /inbox && chown -R app /app
USER app
CMD ["python", "-u", "worker.py"]
