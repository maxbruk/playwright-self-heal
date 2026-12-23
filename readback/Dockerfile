FROM debian:bookworm-slim AS base
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3-venv python3-gi python3-pyatspi gir1.2-gtk-3.0 at-spi2-core libatk-adaptor \
    xvfb dbus-x11 xauth fonts-dejavu-core scrot libgomp1 curl ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && python3 -m venv --system-site-packages /opt/env \
    && useradd -u 10001 --no-create-home reader
ENV PATH="/opt/env/bin:$PATH" HOME=/tmp PYTHONDONTWRITEBYTECODE=1 RUFF_CACHE_DIR=/tmp/ruff \
    OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=2 GSETTINGS_BACKEND=memory
FROM base AS rules
WORKDIR /opt/readback
RUN pip install --no-cache-dir --only-binary=:all: ruff==0.17.3 pytest==8.4.2
USER 10001:10001
COPY . .
ENTRYPOINT ["python","-m","lab"]

FROM base AS model
RUN pip install --no-cache-dir --only-binary=:all: \
    "https://github.com/abetlen/llama-cpp-python/releases/download/v0.3.38/llama_cpp_python-0.3.38-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl#sha256=9a27213ff2b65614f3a25d87cf1721829588ed475650e84ded16a8dedb033426" \
    ruff==0.17.3 pytest==8.4.2
WORKDIR /opt/readback
RUN curl --fail --location --retry 3 -o /opt/qwen.gguf \
    https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/9217f5db79a29953eb74d5343926648285ec7e67/qwen2.5-0.5b-instruct-q4_k_m.gguf \
    && echo "74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db  /opt/qwen.gguf" | sha256sum -c -
USER 10001:10001
COPY . .
ENTRYPOINT ["python","-m","lab"]
