"""
FastAPI app: the HTTP layer.

It loads the conversation for a session, runs the agent, saves the updated
conversation and returns a typed response. Business logic lives in graph.py
and calculators.py, not here.
"""

import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse

from app.db import init_db, list_assessments, load_messages, save_messages
from app.graph import AgentState, run_agent
from app.schemas import AssessmentResult, ChatRequest, ChatResponse, HistoryItem

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("cybercover")

GENERIC_ERROR = "Sorry, something went wrong while processing your request. Please try again."
MISSING_KEY_ERROR = "The server has no OPENAI_API_KEY set. Add it to your .env file and restart."


# Runs once when the server starts: make sure the SQLite tables exist.
@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    init_db()
    yield


app = FastAPI(title="CyberCover AI", lifespan=lifespan)


# Safety net: any unexpected error becomes clean JSON, never a stack trace.
@app.exception_handler(Exception)
async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled error on %s", request.url.path)
    return JSONResponse(status_code=500, content={"type": "error", "message": GENERIC_ERROR})


# Build the "result" part of the response, only when a calculator ran.
# Assumptions come straight from the calculator, not from the LLM's text.
def _build_result(state: AgentState) -> AssessmentResult | None:
    if state["response_type"] != "result":
        return None
    output = state["calculator_output"] or {}
    return AssessmentResult(
        scenario=state["scenario"],
        calculator_output=output,
        explanation=state["response_text"],
        assumptions=output.get("assumptions", []),
    )


# Return a clean "error" ChatResponse. 502 = an upstream service (the LLM) failed.
def _error_response(session_id: str, message: str) -> JSONResponse:
    body = ChatResponse(session_id=session_id, type="error", message=message)
    return JSONResponse(status_code=502, content=body.model_dump())


# Main endpoint: one user message in, one assistant reply out.
# Each call re-runs the graph on the FULL stored conversation (multi-turn).
@app.post("/api/chat", response_model=ChatResponse)
def chat(request: ChatRequest) -> ChatResponse | JSONResponse:
    if not os.getenv("OPENAI_API_KEY"):
        return _error_response(request.session_id, MISSING_KEY_ERROR)

    try:
        messages = load_messages(request.session_id)
        messages.append({"role": "user", "content": request.message})
        state = run_agent(request.session_id, messages)
    except Exception:
        logger.exception("Agent run failed for session %s", request.session_id)
        return _error_response(request.session_id, GENERIC_ERROR)

    # Only save the turn once it succeeded, so a failed call can be retried cleanly.
    messages.append({"role": "assistant", "content": state["response_text"]})
    save_messages(request.session_id, messages)

    return ChatResponse(
        session_id=request.session_id,
        type=state["response_type"],
        message=state["response_text"],
        result=_build_result(state),
    )


# Past calculator runs for a session, newest first.
@app.get("/api/history", response_model=list[HistoryItem])
def history(session_id: str = Query(min_length=1)) -> list[dict]:
    return list_assessments(session_id)


# Liveness check for Docker / monitoring.
@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}
