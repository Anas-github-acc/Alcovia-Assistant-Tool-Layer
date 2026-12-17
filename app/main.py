from __future__ import annotations

import json
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.auth import VALID_ROLES, ToolError, verify_caller
from app.schemas import TOOLS_METADATA
from app.store import DataStore
from app.tools import TOOL_HANDLERS

store = DataStore()
app = FastAPI(title="Alcovia Assistant Tool Layer", version="1.0.0")


def _error_response(code: str, message: str, status_code: int = 400) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"ok": False, "error": {"code": code, "message": message}},
    )


@app.exception_handler(ToolError)
async def tool_error_handler(_: Request, exc: ToolError) -> JSONResponse:
    return _error_response(exc.code, exc.message, exc.status_code)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(_: Request, __: RequestValidationError) -> JSONResponse:
    return _error_response("invalid_request", "Malformed request payload.", 400)


@app.exception_handler(StarletteHTTPException)
async def http_error_handler(_: Request, exc: StarletteHTTPException) -> JSONResponse:
    code = "not_found" if exc.status_code == 404 else "invalid_request"
    return _error_response(code, str(exc.detail or "Request error."), exc.status_code)


@app.exception_handler(Exception)
async def unhandled_error_handler(_: Request, __: Exception) -> JSONResponse:
    return _error_response("invalid_request", "Unexpected internal error.", 500)


@app.get("/tools")
async def get_tools() -> dict[str, Any]:
    return {"tools": TOOLS_METADATA}


@app.post("/reset")
async def reset_state() -> dict[str, Any]:
    store.reset()
    return {"ok": True, "data": {"reset": True}}


@app.post("/tools/{tool_name}")
async def call_tool(tool_name: str, request: Request) -> JSONResponse:
    raw_body = await request.body()
    if not raw_body:
        return _error_response("invalid_request", "Request body must be a JSON object.", 400)

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return _error_response("invalid_request", "Request body must be valid JSON.", 400)

    if not isinstance(payload, dict):
        return _error_response("invalid_request", "Request body must be a JSON object.", 400)

    if tool_name not in TOOL_HANDLERS:
        return _error_response("invalid_request", f"Unknown tool: {tool_name!r}.", 400)

    caller_id = payload.get("caller_id")
    role = payload.get("role")
    args = payload.get("args")

    if not isinstance(caller_id, str) or not caller_id:
        return _error_response("invalid_request", "'caller_id' must be a non-empty string.", 400)
    if not isinstance(role, str) or role not in VALID_ROLES:
        return _error_response(
            "invalid_request",
            "'role' must be one of 'teen', 'parent', or 'coach'.",
            400,
        )
    if args is None:
        args = {}
    elif not isinstance(args, dict):
        return _error_response("invalid_request", "'args' must be a JSON object.", 400)

    verify_caller(store, caller_id, role)
    handler = TOOL_HANDLERS[tool_name]
    data = handler(store, caller_id, role, args)
    return JSONResponse(status_code=200, content={"ok": True, "data": data})
