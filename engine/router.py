"""Routing: decide where each message goes, based on routes.yaml.

In Cloverleaf terms, a route connects an inbound thread to one or more
outbound threads and names the translation (Xlate) applied on the way.
"""

from __future__ import annotations

from dataclasses import dataclass

from engine.parser import HL7Message


class RoutingError(Exception):
    """No route is configured for this message type."""


@dataclass(frozen=True)
class Route:
    message_type: str
    transform: str
    destinations: tuple[str, ...]


class Router:
    def __init__(self, routes_config: dict, known_destinations: set[str],
                 known_transforms: set[str]) -> None:
        self.routes: dict[str, Route] = {}
        for mtype, cfg in routes_config.items():
            route = Route(mtype, cfg["transform"], tuple(cfg["destinations"]))
            # Catch typos in routes.yaml at startup, not when a message arrives.
            if route.transform not in known_transforms:
                raise ValueError(f"Route {mtype}: unknown transform {route.transform!r}")
            for dest in route.destinations:
                if dest not in known_destinations:
                    raise ValueError(f"Route {mtype}: unknown destination {dest!r}")
            self.routes[mtype] = route

    def route(self, msg: HL7Message) -> Route:
        try:
            return self.routes[msg.message_type]
        except KeyError:
            raise RoutingError(f"No route configured for {msg.message_type}") from None
