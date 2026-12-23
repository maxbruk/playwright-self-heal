FROM browser-field:local
WORKDIR /opt/readback
COPY report.html render.py ./
COPY lab/__init__.py lab/__main__.py ./lab/
COPY evidence/positions.svg evidence/results.json evidence/fault-08-*.png ./evidence/
ENTRYPOINT ["python", "render.py"]
