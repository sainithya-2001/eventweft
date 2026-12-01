"""FastAPI application skeleton. Routes from design section 9 arrive in Task 13."""

from fastapi import FastAPI
from pydantic import BaseModel

from eventweft import __version__


class HealthResponse(BaseModel):
    status: str
    version: str


app = FastAPI(title="EVENTWEFT", version=__version__)


@app.get("/health")
def health() -> HealthResponse:
    """Liveness probe used by docker-compose."""
    return HealthResponse(status="ok", version=__version__)
