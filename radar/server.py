from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response

import radar.runtime as runtime_module
from radar.snapshot import build_snapshot

STATIC = Path(__file__).resolve().parent / "static" / "index.html"
FAVICON = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">
<rect width="32" height="32" rx="8" fill="#141a12"/>
<circle cx="16" cy="16" r="9" fill="none" stroke="#d6f25c" stroke-width="1.4"/>
<circle cx="16" cy="16" r="4" fill="none" stroke="#d6f25c" stroke-width="1.4"/>
<circle cx="16" cy="16" r="1.6" fill="#d6f25c"/>
<path d="M16 16 L24 9" stroke="#d6f25c" stroke-width="1.4"/>
</svg>"""


def _runtime():
    if runtime_module.CURRENT is None:
        raise HTTPException(status_code=503, detail="radar is not ready")
    return runtime_module.CURRENT


def create_app() -> FastAPI:
    app = FastAPI(title="Solana Pool Radar", docs_url=None, redoc_url=None)

    @app.get("/")
    def index():
        return FileResponse(STATIC, headers={"Cache-Control": "no-store"})

    @app.get("/favicon.svg")
    def favicon():
        return Response(FAVICON, media_type="image/svg+xml", headers={"Cache-Control": "no-store"})

    @app.get("/api/health")
    def health():
        runtime = _runtime()
        return {"ok": True, "mode": runtime.settings.mode}

    @app.get("/api/snapshot")
    def snapshot():
        runtime = _runtime()
        return build_snapshot(runtime.db, runtime.settings, runtime.client)

    return app


app = create_app()
