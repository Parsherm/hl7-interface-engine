"""A stand-in FHIR server that receives what the engine sends.

It plays the downstream EHR and lab systems. It accepts FHIR resources by
HTTP PUT and keeps them in memory so you can look at them.

Run:   python tools/mock_receiver.py          (listens on port 8081)
Look:  http://localhost:8081/fhir             (counts by resource type)
       http://localhost:8081/fhir/Patient/100001
"""

from __future__ import annotations

import argparse

import uvicorn
from fastapi import FastAPI, HTTPException, Request

app = FastAPI(title="Mock FHIR receiver")
RECEIVED: dict[str, dict[str, dict]] = {}


@app.put("/fhir/{resource_type}/{resource_id}")
async def put_resource(resource_type: str, resource_id: str, request: Request):
    resource = await request.json()
    if resource.get("resourceType") != resource_type or resource.get("id") != resource_id:
        raise HTTPException(400, "resourceType/id in the body must match the URL")
    store = RECEIVED.setdefault(resource_type, {})
    created = resource_id not in store
    store[resource_id] = resource
    print(f"{'Created' if created else 'Updated'} {resource_type}/{resource_id}")
    return resource


@app.get("/fhir")
def summary():
    return {rtype: sorted(items) for rtype, items in RECEIVED.items()}


@app.get("/fhir/{resource_type}/{resource_id}")
def get_resource(resource_type: str, resource_id: str):
    try:
        return RECEIVED[resource_type][resource_id]
    except KeyError:
        raise HTTPException(404, "Not found") from None


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8081)
    args = parser.parse_args()
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
