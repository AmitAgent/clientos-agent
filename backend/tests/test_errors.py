from fastapi import HTTPException
from pydantic import BaseModel

from app.core.errors import AppError


class Item(BaseModel):
    name: str


def _add_routes(app):
    @app.get("/boom")
    async def boom():
        raise RuntimeError("secret internal detail")

    @app.get("/app-error")
    async def app_error():
        raise AppError("workspace_missing", "Workspace not found", status_code=404)

    @app.get("/forbidden")
    async def forbidden():
        raise HTTPException(status_code=403, detail="Nope")

    @app.post("/items")
    async def create_item(item: Item):
        return item


def test_unknown_route_uses_envelope(client):
    response = client.get("/does-not-exist")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_app_error_uses_envelope(app, client):
    _add_routes(app)
    response = client.get("/app-error")
    assert response.status_code == 404
    assert response.json() == {
        "error": {"code": "workspace_missing", "message": "Workspace not found"}
    }


def test_http_exception_uses_envelope(app, client):
    _add_routes(app)
    response = client.get("/forbidden")
    assert response.status_code == 403
    assert response.json() == {"error": {"code": "forbidden", "message": "Nope"}}


def test_validation_error_uses_envelope(app, client):
    _add_routes(app)
    response = client.post("/items", json={})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert "body.name" in error["message"]


def test_unhandled_error_hides_details(app, client):
    _add_routes(app)
    response = client.get("/boom")
    assert response.status_code == 500
    assert response.json() == {
        "error": {"code": "internal_error", "message": "Internal server error"}
    }
    assert "secret" not in response.text
