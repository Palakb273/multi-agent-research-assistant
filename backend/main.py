import re

import json
import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, File, HTTPException, Depends, Security, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse
from backend.templates import TEMPLATES, public_list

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
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)


PLAN_REVIEW_TIMEOUT = 300   # seconds to wait for the user to approve the plan
# Runs whose browser disconnected. Holding a reference keeps the task alive
# until it finishes and saves its report.
BACKGROUND_RUNS: set[asyncio.Task] = set()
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


async def execute_research(query, user_id, token, emit, review_plan=None, document_ids=None,
                           template=None):
    """Run the pipeline, send every event through `emit`, and save the result.

    Both the SSE and WebSocket endpoints use this, so transport and pipeline
    logic stay separate.
    """
    from backend.supabase_client import find_recent_report, load_chunks, log_research_task, update_research_task

    # Same question asked again recently: return the saved report instantly
    # instead of spending another run's worth of free-tier tokens.
    try:
        # Not with documents: the same question over different PDFs is a new question.
        # Nor with a template: the same question as a different report type is new work.
        cached = None if (document_ids or template not in (None, "general")) else find_recent_report(user_id, query, token)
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
            if "trace" in updates:
                # Database not migrated yet (no trace column): never lose the
                # report over its trace. See backend/migrations/003_trace.sql.
                print(f"⚠️  Saving without trace: {e}")
                save({k: v for k, v in updates.items() if k != "trace"})
            else:
                print(f"⚠️  Supabase update failed: {e}")

    async def progress_callback(agent_name, status, data=None):
        await emit({
            "agent": agent_name,
            "status": status,
            "data": str(data)[:500] if data else None,
        })

    doc_chunks = []
    if document_ids:
        try:
            doc_chunks = load_chunks(document_ids, token)
        except Exception as e:
            print(f"⚠️  Could not load documents: {e}")
    try:
        result = await run_research(query, progress_callback, review_plan=review_plan, template=template,
                                    doc_chunks=doc_chunks)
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
        "safety": result.get("safety"),
        "trace": result.get("trace"),
        "token_usage": result.get("token_usage"),
    })
    save({
        "status": "completed",
        # Stored as real JSON (JSONB columns), not as text blobs.
        "sub_tasks": result.get("plan"),
        "sources": result.get("source_list"),
        "analysis": result.get("analysis"),
        "report": result.get("report"),
        "trace": {"spans": result.get("trace"), "token_usage": result.get("token_usage"),
                  "citation_check": result.get("citation_check"), "safety": result.get("safety")},
    })


#Endpoints

MAX_UPLOAD_BYTES = 10 * 1024 * 1024


@app.post("/api/documents")
async def upload_document(file: UploadFile = File(...), auth=Depends(get_current_user)):
    """Upload a PDF: extract text, split into chunks, embed, store for this user."""
    user, token = auth
    from backend.rag.documents import DocumentError, chunk_pages, extract_pages
    from backend.rag.retrieval import embed
    from backend.supabase_client import save_document

    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="PDFs can be at most 10 MB.")
    if not data.startswith(b"%PDF"):
        raise HTTPException(status_code=400, detail="Only PDF files are supported.")
    try:
        pages = extract_pages(data)
    except DocumentError as e:
        raise HTTPException(status_code=400, detail=str(e))
    chunks = chunk_pages(pages)
    # Embedding is CPU work: run it off the event loop. If it fails, the
    # document is still searchable by keywords.
    try:
        vectors = await asyncio.to_thread(embed, [c["content"] for c in chunks])
    except Exception as e:
        print(f"⚠️  Embedding failed, storing without vectors: {e}")
        vectors = None
    if vectors:
        for c, v in zip(chunks, vectors):
            c["embedding"] = v
    name = (file.filename or "document.pdf")[:200]
    # An unhandled error would reach the browser without CORS headers and show
    # only "Failed to fetch"; return a real message instead.
    try:
        doc = save_document(user.id, token, name, len(pages), chunks)
    except Exception as e:
        print(f"⚠️  Could not save document: {e}")
        raise HTTPException(
            status_code=500,
            detail="Could not save the document. Check that the documents tables exist "
                   "(backend/migrations/002_documents.sql).",
        )
    return {"id": doc["id"], "name": name, "pages": len(pages), "chunks": len(chunks)}


@app.get("/api/documents")
async def get_documents(auth=Depends(get_current_user)):
    from backend.supabase_client import list_documents
    user, token = auth
    return list_documents(user.id, token)


@app.delete("/api/documents/{document_id}")
async def remove_document(document_id: str, auth=Depends(get_current_user)):
    from backend.supabase_client import delete_document
    _, token = auth
    if not delete_document(document_id, token):
        raise HTTPException(status_code=404, detail="Document not found.")
    return {"deleted": document_id}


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
        """Returns "cancel" when the user cancels, "disconnect" when the socket drops."""
        while True:
            try:
                message = await websocket.receive_json()
            except Exception:
                return "disconnect"
            kind = message.get("type")
            if kind == "cancel":
                cancelled.set()
                return "cancel"
            if kind in ("plan", "approve"):
                await review_answers.put(message)

    async def review_plan(plan):
        await websocket.send_json({"agent": "planner", "status": "review", "plan": plan})
        try:
            answer = await asyncio.wait_for(review_answers.get(), timeout=PLAN_REVIEW_TIMEOUT)
        except asyncio.TimeoutError:
            return {}   # no answer: continue with the planner's plan
        return {"plan": answer["plan"]} if answer.get("type") == "plan" and answer.get("plan") else {}

    detached = asyncio.Event()

    async def emit(message):
        """Send progress while the browser is connected; after it leaves, the
        run carries on silently and its report is saved to history."""
        if detached.is_set():
            return
        try:
            await websocket.send_json(message)
        except Exception:
            detached.set()

    run = asyncio.create_task(execute_research(
        query, user.id, token, emit,
        review_plan=review_plan if start.get("review_plan") else None,
        document_ids=[str(d) for d in (start.get("document_ids") or [])][:10],
        template=start.get("template") if start.get("template") in TEMPLATES else None,
    ))
    reader = asyncio.create_task(read_client())
    done, _ = await asyncio.wait({run, reader}, return_when=asyncio.FIRST_COMPLETED)

    if reader in done and reader.result() == "cancel":
        run.cancel()
        try:
            await websocket.send_json({"agent": "run", "status": "cancelled"})
        except Exception:
            pass
    elif reader in done:
        # Browser left (refresh, closed tab, lost connection) without cancelling:
        # finish the run in the background instead of wasting what it has spent.
        detached.set()
        review_answers.put_nowait({"type": "approve"})   # nobody left to review the plan
        BACKGROUND_RUNS.add(run)
        run.add_done_callback(BACKGROUND_RUNS.discard)
        print(f"ℹ️  Client disconnected; finishing run in the background ({len(BACKGROUND_RUNS)} active)")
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


_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


@app.post("/api/research/{task_id}/share")
async def share_research(task_id: str, auth=Depends(get_current_user)):
    """Create a public link for one of your completed reports."""
    _, token = auth
    if not _UUID.match(task_id):
        raise HTTPException(status_code=404, detail="Report not found")
    from backend.supabase_client import set_share
    share_id = await asyncio.to_thread(set_share, task_id, token, True)
    if not share_id:
        raise HTTPException(status_code=404, detail="Report not found")
    return {"share_id": share_id}


@app.delete("/api/research/{task_id}/share")
async def unshare_research(task_id: str, auth=Depends(get_current_user)):
    """Turn a share link off; the old link stops working."""
    _, token = auth
    if not _UUID.match(task_id):
        raise HTTPException(status_code=404, detail="Report not found")
    from backend.supabase_client import set_share
    if await asyncio.to_thread(set_share, task_id, token, False) is False:
        raise HTTPException(status_code=404, detail="Report not found")
    return {"shared": False}


class ArchiveRequest(BaseModel):
    archived: bool = True


@app.post("/api/research/{task_id}/archive")
async def archive_research(task_id: str, body: ArchiveRequest, auth=Depends(get_current_user)):
    """Hide a report from the main history list (or bring it back)."""
    _, token = auth
    if not _UUID.match(task_id):
        raise HTTPException(status_code=404, detail="Report not found")
    from backend.supabase_client import set_archived
    try:
        ok = await asyncio.to_thread(set_archived, task_id, token, body.archived)
    except Exception as e:
        print(f"⚠️  Could not archive report: {e}")
        raise HTTPException(status_code=500, detail="Could not archive the report. "
                            "Run backend/migrations/005_archive_delete.sql.")
    if not ok:
        raise HTTPException(status_code=404, detail="Report not found")
    return {"archived": body.archived}


@app.delete("/api/research/{task_id}")
async def delete_research_route(task_id: str, auth=Depends(get_current_user)):
    """Delete one of your reports for good."""
    _, token = auth
    if not _UUID.match(task_id):
        raise HTTPException(status_code=404, detail="Report not found")
    from backend.supabase_client import delete_research
    try:
        ok = await asyncio.to_thread(delete_research, task_id, token)
    except Exception as e:
        print(f"⚠️  Could not delete report: {e}")
        raise HTTPException(status_code=500, detail="Could not delete the report.")
    if not ok:
        # Also what RLS returns before migration 005 adds the delete policy.
        raise HTTPException(status_code=404, detail="Report not found, or deleting is not "
                            "enabled yet (run backend/migrations/005_archive_delete.sql).")
    return {"deleted": task_id}


@app.get("/api/shared/{share_id}")
async def shared_report(share_id: str):
    """Public: read a shared report. Returns only the question, report and chart."""
    if not _UUID.match(share_id.lower()):
        raise HTTPException(status_code=404, detail="Shared report not found")
    from backend.supabase_client import get_shared_report
    row = await asyncio.to_thread(get_shared_report, share_id.lower())
    if not row:
        raise HTTPException(status_code=404, detail="Shared report not found")
    return {"query": row["query"], "report": row["report"], "created_at": row["created_at"],
            "chart_data": _chart_from_analysis(row.get("analysis") or "")}


@app.get("/api/templates")
async def templates():
    """Research types the user can pick (public)."""
    return public_list()


@app.get("/api/health")
async def health_check():
    return {"status": "healthy", "service": "multi-agent-research-assistant"}
