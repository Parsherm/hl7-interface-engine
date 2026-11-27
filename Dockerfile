# One image runs both the engine and the mock FHIR receiver.
FROM python:3.12-slim

# tclsh runs the Tcl inbound filters.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tcl \
    && rm -rf /var/lib/apt/lists/*

# Show print() and log output immediately in `docker compose logs`.
ENV PYTHONUNBUFFERED=1

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# 2575 = HL7 over MLLP, 8080 = dashboard
EXPOSE 2575 8080
CMD ["python", "-m", "engine.main"]
