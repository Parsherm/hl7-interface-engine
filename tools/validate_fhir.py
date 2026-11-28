"""Validate the engine's FHIR output against the official FHIR R4 specification.

For every valid sample message, this runs the same transform the engine uses,
then asks a real FHIR server to check each resource with the standard
`$validate` operation. The server answers with an OperationOutcome listing
any problems, each with a severity: fatal, error, warning or information.

Usage:
    python tools/validate_fhir.py                       # public HAPI test server
    python tools/validate_fhir.py --warnings            # also list warnings
    python tools/validate_fhir.py --server http://localhost:8090/fhir

Exit code 0 = no errors, 1 = errors found, 2 = server unreachable.
Only fictional sample data is sent.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import httpx
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.parser import HL7Error, parse_and_validate      # noqa: E402
from engine.transforms import TRANSFORMS                     # noqa: E402

DEFAULT_SERVER = "https://hapi.fhir.org/baseR4"


def resources_from_samples(samples_dir: Path, routes: dict) -> list[tuple[str, dict]]:
    """Transform every valid sample the way the engine would."""
    found = []
    for path in sorted(samples_dir.glob("*.hl7")):
        try:
            msg = parse_and_validate(path.read_text(encoding="utf-8"))
        except HL7Error:
            continue                                  # invalid samples are rejected on purpose
        route = routes.get(msg.message_type)
        if route:
            for resource in TRANSFORMS[route["transform"]](msg):
                found.append((path.name, resource))
    return found


def validate(client: httpx.Client, server: str, resource: dict) -> list[dict]:
    """Ask the server to validate one resource. Returns the OperationOutcome issues."""
    url = f"{server.rstrip('/')}/{resource['resourceType']}/$validate"
    resp = client.post(url, json=resource,
                       headers={"Content-Type": "application/fhir+json",
                                "Accept": "application/fhir+json"})
    outcome = resp.json()
    if outcome.get("resourceType") != "OperationOutcome":
        raise ValueError(f"Unexpected response from {url}: HTTP {resp.status_code}")
    return outcome.get("issue", [])


def describe(issue: dict) -> str:
    where = ", ".join(issue.get("expression") or issue.get("location") or [])
    text = issue.get("diagnostics") or issue.get("details", {}).get("text", "")
    return f"{where}: {text}" if where else text


def run(server: str, show_warnings: bool, client: httpx.Client | None = None) -> int:
    routes = yaml.safe_load((ROOT / "routes.yaml").read_text(encoding="utf-8"))["routes"]
    resources = resources_from_samples(ROOT / "samples", routes)
    client = client or httpx.Client(timeout=60)
    print(f"Validating {len(resources)} FHIR resources against {server}\n")

    total_errors = 0
    for sample, resource in resources:
        label = f"{resource['resourceType']}/{resource['id']}"
        try:
            issues = validate(client, server, resource)
        except (httpx.HTTPError, ValueError) as exc:
            print(f"Could not reach the validation server: {exc}")
            print("Public test servers are sometimes busy or down; try again in a few minutes.")
            return 2
        errors = [i for i in issues if i.get("severity") in ("fatal", "error")]
        warnings = [i for i in issues if i.get("severity") == "warning"]
        total_errors += len(errors)
        verdict = "INVALID" if errors else "valid"
        print(f"{verdict:8} {label:28} from {sample}  "
              f"({len(errors)} errors, {len(warnings)} warnings)")
        for issue in errors:
            print(f"           error    {describe(issue)}")
        if show_warnings:
            for issue in warnings:
                print(f"           warning  {describe(issue)}")

    print(f"\n{'All resources are valid FHIR R4.' if not total_errors else f'{total_errors} errors found.'}")
    return 1 if total_errors else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate FHIR output against the R4 spec")
    parser.add_argument("--server", default=DEFAULT_SERVER, help="FHIR base URL")
    parser.add_argument("--warnings", action="store_true", help="also list warnings")
    args = parser.parse_args()
    return run(args.server, args.warnings)


if __name__ == "__main__":
    raise SystemExit(main())
