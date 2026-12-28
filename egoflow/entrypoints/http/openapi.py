"""Keep validation-error documentation aligned with compatibility handlers."""

from fastapi import APIRouter, FastAPI
from fastapi.routing import APIRoute


def install_contract_openapi(app: FastAPI, *routers: APIRouter) -> None:
    original = app.openapi

    def openapi() -> dict[str, object]:
        schema = original()
        for route in (route for router in routers for route in router.routes):
            if not isinstance(route, APIRoute) or not route.include_in_schema:
                continue
            # Explicit 400 responses opt in to the compatibility validation status.
            # Leave explicit business 422 responses and unmigrated routes alone.
            if 400 not in route.responses or 422 in route.responses:
                continue
            for method in route.methods or ():
                operation = schema.get("paths", {}).get(route.path_format, {}).get(method.lower())
                if operation:
                    operation["responses"].pop("422", None)
        return schema

    app.openapi = openapi  # type: ignore[method-assign]
