"""Entry point: launch uvicorn."""
import os

import uvicorn

DEV_MODE = os.environ.get("DEV_MODE", "false").lower() == "true"

uvicorn.run(
    "app.main:create_app",
    factory=True,
    host="0.0.0.0",
    port=8099,
    reload=DEV_MODE,
    log_level="info",
    access_log=True,
    workers=1,
)
