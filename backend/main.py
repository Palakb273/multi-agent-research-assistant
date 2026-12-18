import re

import json
import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Depends, Security, WebSocket, WebSocketDisconnect
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from backend.crew import run_research
from backend.config import get_supabase_client, ALLOWED_ORIGINS


#Authentication 
security = HTTPBearer()

def verify_token(token: str):
    """Return the Supabase user for a JWT, or raise 401."""
    if not token:
        raise HTTPException(status_code=401, detail="Missing auth token")
    try:
        supabase = get_supabase_client()
        user_response = supabase.auth.get_user(token)
    except Exception as e:
        raise HTTPException(status_code=401, detail=f"Authentication failed: {str(e)}")
    if not user_response or not user_response.user:
        raise HTTPException(status_code=401, detail="Invalid auth token")
    return user_response.user


def get_current_user(credentials: HTTPAuthorizationCredentials = Security(security)):
    token = credentials.credentials
    return verify_token(token), token


#Request/Response Models 
class ResearchRequest(BaseModel):
    query: str


class ResearchHistoryItem(BaseModel):
    id: str
    query: str
    status: str
    created_at: str


#App Setup
@asynccontextmanager
async def lifespan(app: FastAPI):
    print("🚀 Multi-Agent Research Assistant API starting...")
    print("📚 Docs available at http://localhost:8000/docs")
    yield
    print("👋 Shutting down...")


app = FastAPI(
    title="Multi-Agent Research Assistant",
    description="AI-powered research report generation using 4 specialized agents",
    version="1.0.0",
    lifespan=lifespan,
)

# Only the frontends listed in ALLOWED_ORIGINS may call this API from a browser.
# A wildcard origin together with credentials would let any website use a
# logged-in user's session.
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type"],
)


PLAN_REVIEW_TIMEOUT = 300   # seconds to wait for the user to approve the plan
_CHART_BLOCK = re.compile(r"## Visualization Data\s*```json\s*(\[.*?\])\s*```", re.S)


def _chart_from_analysis(analysis):
    """Saved analyses end with the chart data as a JSON block (see graph.py)."""
    match = _CHART_BLOCK.search(analysis or "")
    if not match:
        return None
    try:
        return json.loads(match.group(1))
    except ValueError:
        return None


async def execute_research(query, user_id, token, emit, review_plan=None):
    """Run the pipeline, send every event through `emit`, and save the result.

    Both the SSE and WebSocket endpoints use this, so transport and pipeline
    logic stay separate.
    """
    from backend.supabase_client import find_recent_report, log_research_task, update_research_task

    # Same question asked again recently: return the saved report instantly
    # instead of spending another run's worth of free-tier tokens.
    try:
        cached = find_recent_report(user_id, query, token)
    except Exception as e:
        cached = None
        print(f"⚠️  Cache lookup skipped: {e}")
    if cached:
        await emit({"agent": "run", "status": "started", "task_id": cached["id"]})
        await emit({
            "agent": "complete",
            "status": "done",
            "report": cached["report"],
            "chart_data": _chart_from_analysis(cached.get("analysis")),
            "task_id": cached["id"],
            "cached": True,
        })
        return

    task_record = None
    try:
        task_record = log_research_task(query, user_id, token)
    except Exception as e:
        print(f"⚠️  Supabase logging skipped: {e}")
    task_id = task_record["id"] if task_record else None

    # Sent first so the client can link this live run to its history row.
    await emit({"agent": "run", "status": "started", "task_id": task_id})

    def save(updates):
        if not task_id:
            return
        try:
            update_research_task(task_id, updates, token)
        except Exception as e:
            print(f"⚠️  Supabase update failed: {e}")

    async def progress_callback(agent_name, status, data=None):
        await emit({
            "agent": agent_name,
            "status": status,
            "data": str(data)[:500] if data else None,
        })

    try:
        result = await run_research(query, progress_callback, review_plan=review_plan)
    except asyncio.CancelledError:
        save({"status": "cancelled"})
        raise
    except Exception as e:
        await emit({"agent": "error", "status": "failed", "data": str(e)})
        save({"status": "failed"})
        return

    await emit({
        "agent": "complete",
        "status": "done",
        "report": result.get("report", ""),
        "chart_data": result.get("chart_data"),
        "task_id": task_id,
    })
    save({
        "status": "completed",
        # Stored as real JSON (JSONB columns), not as text blobs.
        "sub_tasks": result.get("plan"),
        "sources": result.get("source_list"),
        "analysis": result.get("analysis"),
        "report": result.get("report"),
    })


#Endpoints

@app.post("/api/research")
async def start_research(
    request: ResearchRequest, 
    auth_data=Depends(get_current_user)
):
    
    if not request.query.strip():
        raise HTTPException(status_code=400, detail="Research query cannot be empty")

    user, token = auth_data

    async def event_generator():
        event_queue = asyncio.Queue()

        async def run_pipeline():
            try:
                await execute_research(request.query, user.id, token, event_queue.put)
            finally:
                await event_queue.put(None)

        asyncio.create_task(run_pipeline())

        # Yield events as they come
        while True:
            event = await event_queue.get()
            if event is None:
                break
            yield {
                "event": "message",
                "data": json.dumps(event),
            }

    return EventSourceResponse(event_generator())


@app.websocket("/ws/research")
async def research_socket(websocket: WebSocket):
    """Two-way research channel.

    Browsers can't set an Authorization header on a WebSocket, so the token
    arrives in the first message:
        client -> {"type": "start", "token": "...", "query": "..."}
        server -> {"agent": ..., "status": ..., "data": ...}   (many)
        client -> {"type": "cancel"}                           (any time)
    """
    await websocket.accept()

    try:
        start = await asyncio.wait_for(websocket.receive_json(), timeout=10)
    except (asyncio.TimeoutError, WebSocketDisconnect, ValueError):
        await websocket.close(code=1008, reason="Expected a start message")
        return

    query = (start.get("query") or "").strip()
    if start.get("type") != "start" or not query:
        await websocket.close(code=1008, reason="Expected {type: start, token, query}")
        return

    try:
        user = verify_token(start.get("token") or "")
    except HTTPException:
        await websocket.close(code=1008, reason="Invalid auth token")
        return
    token = start["token"]

    # One reader for everything the client sends during the run: "cancel"
    # stops it, "plan"/"approve" answer the plan review.
    review_answers: asyncio.Queue = asyncio.Queue()
    cancelled = asyncio.Event()

    async def read_client():
        while True:
            message = await websocket.receive_json()
            kind = message.get("type")
            if kind == "cancel":
                cancelled.set()
                return
            if kind in ("plan", "approve"):
                await review_answers.put(message)

    async def review_plan(plan):
        await websocket.send_json({"agent": "planner", "status": "review", "plan": plan})
        try:
            answer = await asyncio.wait_for(review_answers.get(), timeout=PLAN_REVIEW_TIMEOUT)
        except asyncio.TimeoutError:
            return {}   # no answer: continue with the planner's plan
        return {"plan": answer["plan"]} if answer.get("type") == "plan" and answer.get("plan") else {}

    run = asyncio.create_task(execute_research(
        query, user.id, token, websocket.send_json,
        review_plan=review_plan if start.get("review_plan") else None,
    ))
    reader = asyncio.create_task(read_client())
    done, _ = await asyncio.wait({run, reader}, return_when=asyncio.FIRST_COMPLETED)

    if reader in done:
        # The client cancelled, or the socket dropped (receive raised).
        run.cancel()
        try:
            await websocket.send_json({"agent": "run", "status": "cancelled"})
        except Exception:
            pass
    else:
        reader.cancel()

    try:
        await websocket.close()
    except Exception:
        pass


@app.get("/api/history")
async def get_history(auth_data=Depends(get_current_user)):
    user, token = auth_data
    try:
        from backend.supabase_client import get_research_history
        history = get_research_history(user.id, token)
        return {"history": history}
    except Exception as e:
        return {"history": [], "warning": str(e)}


@app.get("/api/research/{task_id}")
async def get_research(task_id: str, auth_data=Depends(get_current_user)):
    user, token = auth_data
    try:
        from backend.supabase_client import get_research_by_id
        # The authenticated client respects RLS natively
        task = get_research_by_id(task_id, token)
        if not task:
            raise HTTPException(status_code=404, detail="Research task not found")
            
        # Extra security check: make sure the task belongs to the user
        if task.get("user_id") != user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not have access to this task")
            
        return task
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/health")
async def health_check():
    return {"status": "healthy", "service": "multi-agent-research-assistant"}
