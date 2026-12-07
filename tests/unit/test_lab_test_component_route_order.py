"""Regression test for lab-test-component route ordering.

FastAPI matches routes in registration order, so a static path such as
``/components/search`` that is registered *after* ``/components/{component_id}``
is never reached: the parameterized route claims the request and fails int
parsing on the literal "search", returning HTTP 422. This silently broke both
the frontend (labTestComponentApi search/abnormal) and the MCP server's
search_lab_components tool.
"""

from app.api.v1.endpoints import lab_test_component


def _route_index(router, path: str, method: str = "GET") -> int:
    for i, route in enumerate(router.routes):
        methods = getattr(route, "methods", None) or set()
        if route.path == path and method in methods:
            return i
    raise AssertionError(f"route {method} {path} not registered")


def test_static_component_routes_registered_before_component_id_route():
    router = lab_test_component.router

    id_index = _route_index(router, "/components/{component_id}")
    for static_path in ("/components/search", "/components/abnormal"):
        assert _route_index(router, static_path) < id_index, (
            f"{static_path} is registered after /components/{{component_id}}; "
            "requests to it would 422 on int parsing of the literal path segment"
        )


def test_search_and_abnormal_still_resolve_to_their_own_handlers():
    # The literal path segments must match the search/abnormal handlers, not
    # the by-id handler: walk the routes the way the router would.
    from starlette.routing import Match

    for path, expected in (
        ("/components/search", "search_lab_test_components"),
        ("/components/abnormal", "get_abnormal_lab_test_components"),
        ("/components/123", "get_lab_test_component"),
    ):
        scope = {"type": "http", "method": "GET", "path": path}
        matched = [
            route.endpoint.__name__
            for route in lab_test_component.router.routes
            if route.matches(scope)[0] == Match.FULL
        ]
        assert expected in matched, f"{path} did not resolve to {expected}"