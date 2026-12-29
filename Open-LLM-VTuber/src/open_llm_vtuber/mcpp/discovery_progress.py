"""Progress of the current model's directory search, never an execution grant."""
from __future__ import annotations

import hashlib
import json

from .tool_identity import split_identity


class DiscoveryProgress:
    """Compare capabilities, not search strings, clocks or provider call ids.

    The model can explore as long as it is finding new owners, tools, schemas
    or choices. Rephrasing the same search moves to an actionable next step.
    Actual results can justify a new search (pagination, related owners, etc.).
    """

    def __init__(self):
        self._seen = set()
        self._choices = set()
        self._step = "discover"
        self.offered = "discover"
        self._offered_services = set()
        self.exhausted = False

    def _new(self, kind, item):
        data = json.dumps(item, sort_keys=True, ensure_ascii=False).encode()
        stamp = kind, hashlib.sha256(data).digest()
        if stamp in self._seen:
            return False
        self._seen.add(stamp)
        return True

    def present(self, result, functions, signatures, revisions=None):
        """Return a model projection. The full owner result stays unchanged."""
        first = not self._seen
        previous = len(self._seen)
        projected = dict(result)
        # A timestamp, arbitrary misspelling or description of the same error
        # cannot extend the search. New choices and changed contracts can.
        services = result.get("services", {})
        for service, info in services.items():
            self._new("owner", (service, info.get("connected"), (revisions or {}).get(service, info.get("schema_digest")),
                                info.get("count"), info.get("reason")))
        for name, alias in functions.items():
            self._new("loaded", (name, alias, signatures[name]))
        service_loads = result.get("service_loads", {})
        for field in ("matches", "available_on_miss"):
            shown = []
            for row in result.get(field, []):
                if row.get("allowed", True) or row.get("reason_code") == "confirmation_required":
                    self._choices.add(row["name"])
                choice = {k: v for k, v in row.items() if k != "recommended"}
                is_new = self._new(field, choice)
                if service_loads.get(split_identity(row["name"])[0]) == "select_tool":
                    # An explicit correction can explain a previously seen
                    # choice once. Repeating the same redirect still stalls.
                    is_new = self._new("service_choice", choice) or is_new
                if is_new:
                    shown.append(row)
            if field in projected:
                projected[field] = shown
        for field in ("owner_instructions", "output_schemas"):
            if field in projected:
                projected[field] = {k: v for k, v in projected[field].items() if self._new(field, (k, v))}
        if services and result.get("recovery") and not result.get("matches"):
            # One new opportunity to narrow a broad miss by an actual owner.
            # Rewording the query is not progress.
            self._new("browse_after_miss", sorted(services))
        if first:
            self._seen.add(("initial", b""))

        projected["call_as"] = functions
        if len(self._seen) > previous:
            self._step = "discover"
        elif functions:
            self._step = "execute"
        elif self._choices and self.offered != "load":
            self._step = "load"
        else:
            self._step = "answer"
        if self._step != "discover":
            projected.pop("services", None)
            projected["no_new_capabilities"] = True
        return projected

    def offer(self, functions, bootstrap, services=()):
        """Freeze the directory schema for a whole provider response."""
        self.offered = self._step
        self._offered_services = set(services)
        if self.offered == "execute" and not functions:
            # A disappearing schema invalidates the old choice. Let the owner
            # publish a fresh snapshot instead of invoking an obsolete alias.
            self.offered = "discover"
        if self.offered == "discover":
            return bootstrap
        if self.offered == "load":
            return {
                "type": "object",
                "properties": {"load": {"type": "array", "uniqueItems": True, "minItems": 1,
                                         "items": {"type": "string", "enum": sorted(self._choices)}}},
                "required": ["load"], "additionalProperties": False,
            }
        return None

    def accepts(self, arguments):
        if self.offered == "discover":
            return True
        if self.offered != "load" or not isinstance(arguments, dict) or set(arguments) != {"load"}:
            return False
        names = arguments["load"]
        return bool(isinstance(names, list) and names and
                    all(isinstance(name, str) and (name in self._choices or name in self._offered_services)
                        for name in names))

    def prompt(self, functions):
        if self.offered == "load":
            return "\nThe directory has no new results. Load the relevant canonical names from the offered list or explain what is missing."
        if self.offered == "answer":
            return "\nNo callable function was found. State what is missing. Do not claim that any data was obtained from discovery."
        if not functions:
            return ""
        return (
            "\nCurrent callable functions (canonical identity -> exact API function name): "
            + json.dumps(functions, ensure_ascii=False, separators=(",", ":"))
            + ". For any remaining operation, call its API function name directly. "
              "Do not rediscover loaded tools. Only search for a different capability if needed. "
              "Loading alone is not execution."
        )

    def operation(self):
        # A domain step separates discovery phases. The provider histories,
        # schema checks, operation receipts and permission gates are untouched.
        self._seen.clear()
        self._choices.clear()
        self._step = "discover"
