from fastapi import FastAPI

app = FastAPI(title="SAFWAT AI", version="0.1.0")


@app.get("/health", tags=["system"])
def health() -> dict[str, str]:
    return {"status": "ok", "service": "safwat-ai"}


@app.get("/api/v1/identity", tags=["agent"])
def identity() -> dict[str, object]:
    return {
        "name": "SAFWAT AI",
        "language": "ar",
        "mode": "standalone",
        "autonomy": "high_with_approval_gates",
        "operating_cycle": ["understand", "inspect", "analyze", "decide", "execute", "verify", "document"],
    }
