"""FastAPI application for the local IMU real-time dashboard."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .realtime import RealtimeHub


_STATIC_DIR = Path(__file__).resolve().parent / "static"
_INDEX_FILE = _STATIC_DIR / "index.html"


def create_app(
    hub: RealtimeHub,
    csv_path: str | Path | None = None,
) -> FastAPI:
    """Create a self-contained local dashboard application.

    ``csv_path`` is resolved when the app is created, but it may be created
    later by the recorder.  The download endpoint checks its existence on each
    request so the button starts working while a capture is still in progress.
    """

    resolved_csv_path = (
        Path(csv_path).expanduser().resolve() if csv_path is not None else None
    )
    app = FastAPI(
        title="IMU Real-time Dashboard",
        description="Local-only live view of IMU acquisition data.",
        version="1.0.0",
        docs_url=None,
        redoc_url=None,
    )
    app.state.realtime_hub = hub
    app.state.csv_path = resolved_csv_path

    @app.get("/", include_in_schema=False)
    async def dashboard() -> FileResponse:
        if not _INDEX_FILE.is_file():
            raise HTTPException(status_code=500, detail="Dashboard assets are missing")
        return FileResponse(
            _INDEX_FILE,
            media_type="text/html; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/snapshot", include_in_schema=False)
    async def snapshot() -> JSONResponse:
        return JSONResponse(
            {
                "type": "snapshot",
                "snapshot": hub.snapshot(),
                "csv": _csv_status(resolved_csv_path),
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/status", include_in_schema=False)
    async def status() -> JSONResponse:
        state = hub.snapshot()
        return JSONResponse(
            {
                "ok": True,
                "record_count": state["record_count"],
                "metrics": state["metrics"],
                "csv": _csv_status(resolved_csv_path),
            },
            headers={"Cache-Control": "no-store"},
        )

    async def download_csv() -> FileResponse:
        if resolved_csv_path is None:
            raise HTTPException(
                status_code=404, detail="This session has no CSV output configured"
            )
        if not resolved_csv_path.is_file():
            raise HTTPException(
                status_code=404, detail="The CSV file has not been created yet"
            )
        return FileResponse(
            resolved_csv_path,
            media_type="text/csv; charset=utf-8",
            filename=resolved_csv_path.name,
            headers={"Cache-Control": "no-store"},
        )

    app.add_api_route(
        "/api/csv",
        download_csv,
        methods=["GET"],
        name="download_csv",
        include_in_schema=False,
    )
    # A readable alias is convenient for users and backwards-compatible with
    # early CLI prototypes.
    app.add_api_route(
        "/download/csv",
        download_csv,
        methods=["GET"],
        include_in_schema=False,
    )

    @app.websocket("/ws")
    async def websocket_stream(websocket: WebSocket) -> None:
        await websocket.accept()
        try:
            # Subscribe before taking the snapshot so no record can be lost in
            # the hand-off from initial history to live events.
            async with hub.subscriber(max_queue=512) as queue:
                await websocket.send_json(
                    {
                        "type": "snapshot",
                        "snapshot": hub.snapshot(),
                        "csv": _csv_status(resolved_csv_path),
                    }
                )
                while True:
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=10.0)
                    except asyncio.TimeoutError:
                        event = {
                            "type": "heartbeat",
                            "metrics": hub.snapshot()["metrics"],
                            "csv": _csv_status(resolved_csv_path),
                        }
                    await websocket.send_json(event)
        except WebSocketDisconnect:
            return
        except (ConnectionError, RuntimeError):
            # Starlette may surface an already-closed socket as RuntimeError.
            return

    app.mount(
        "/static",
        StaticFiles(directory=str(_STATIC_DIR), check_dir=True),
        name="static",
    )
    return app


def run_web_server(
    hub: RealtimeHub,
    csv_path: str | Path | None = None,
    host: str = "127.0.0.1",
    port: int = 8000,
) -> None:
    """Run uvicorn; suitable as a ``threading.Thread`` target."""

    try:
        import uvicorn
    except ImportError as exc:  # pragma: no cover - depends on optional install
        raise RuntimeError(
            "Web dashboard requires FastAPI and uvicorn. Install the web extras first."
        ) from exc

    app = create_app(hub=hub, csv_path=csv_path)
    config = uvicorn.Config(
        app=app,
        host=host,
        port=int(port),
        log_level="info",
        access_log=False,
    )
    server = uvicorn.Server(config)

    # Old uvicorn releases install OS signal handlers unconditionally.  A
    # no-op keeps those releases usable when --web starts this in a worker.
    if threading.current_thread() is not threading.main_thread() and hasattr(
        server, "install_signal_handlers"
    ):
        server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
    server.run()


def _csv_status(csv_path: Path | None) -> dict[str, object]:
    return {
        "configured": csv_path is not None,
        "available": bool(csv_path and csv_path.is_file()),
        "filename": csv_path.name if csv_path is not None else None,
        "url": "/api/csv" if csv_path is not None else None,
    }


__all__ = ["create_app", "run_web_server"]
