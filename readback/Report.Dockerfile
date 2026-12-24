FROM browser-field:local
WORKDIR /opt/readback
COPY report.html explorer.js explorer.css bundle.py render.py ./
COPY audit.py costs.py positions.py timelines.py ordering.py ./
COPY agent/__init__.py agent/controller.py ./agent/
COPY lab/__init__.py lab/__main__.py lab/journal.py lab/cases.py lab/ordering.py lab/workloads.py lab/validation.py ./lab/
COPY evidence/*.svg evidence/*.json evidence/fault-08-*.png evidence/mousepad-*.png evidence/scope-*.png ./evidence/
ENTRYPOINT ["python", "render.py"]
