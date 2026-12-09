"""SSE events per generation (filled in by the progress story; the EventPoller lives here)."""

from fastapi import APIRouter

router = APIRouter(prefix="/api", tags=["events"])
