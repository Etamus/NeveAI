"""macOS-only entry point and instance identity for safe launcher health checks."""

import os
from neveai.main import app


if os.environ.get("NEVE_MACOS_INSTANCE"):
    # An existing persisted preference must not re-enable an integration that
    # this native installation cannot launch.
    runtime = getattr(app.state, "config", None)
    if runtime is not None:
        for name in ("ENABLE_VIDEO_GENERATION", "ENABLE_STABLE_DIFFUSION", "ENABLE_MUSIC_GENERATION"):
            value = name != "ENABLE_VIDEO_GENERATION" and os.environ.get(name) == "true"
            if getattr(runtime, name) != value:
                setattr(runtime, name, value)


@app.get("/health/macos", include_in_schema=False)
async def macos_health():
    return {"instance": os.environ.get("NEVE_MACOS_INSTANCE", "")}


# The frontend is mounted at "/" by neveai.main. Register the identity route
# before that catch-all; otherwise health checks receive index.html forever.
app.router.routes.insert(0, app.router.routes.pop())
