FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
    chromium python3-venv python3-tk xvfb scrot xdotool xauth fonts-liberation \
    ca-certificates tesseract-ocr && rm -rf /var/lib/apt/lists/*
RUN python3 -m venv --system-site-packages /opt/driver \
    && /opt/driver/bin/pip install --no-cache-dir playwright==1.65.2
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 && rm -rf /var/lib/apt/lists/*
WORKDIR /opt/lab/field
COPY scenarios.py targets.py guest.py desktop.py tasks.py contract.py verify_desktop.py ./
ENV HOME=/tmp XDG_RUNTIME_DIR=/tmp/runtime PATH="/opt/driver/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
WORKDIR /opt/lab
ENTRYPOINT ["python", "-m", "field.guest"]
