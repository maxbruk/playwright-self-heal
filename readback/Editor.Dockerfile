FROM readback:local
USER root
RUN apt-get update && apt-get install -y --no-install-recommends mousepad  && rm -rf /var/lib/apt/lists/*
USER 10001:10001
COPY . .
