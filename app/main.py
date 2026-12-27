from fastapi import FastAPI

from app.incident_api import router

app = FastAPI(title="CloudOps", version="0.1.0")
app.include_router(router)


@app.get("/health")
def health_check():
    return {"status": "ok"}
