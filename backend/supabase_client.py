"""
supabase_client.py — Supabase Database Integration
====================================================
WHY THIS FILE EXISTS:
We need PERSISTENT STORAGE for research history. Without this:
- Users lose all research when the app restarts
- There's no way to revisit or compare past research
- We can't track what topics have been researched before

Supabase provides:
1. Hosted PostgreSQL — reliable, scalable database
2. REST API — no need to write raw SQL in our Python code
3. Free tier — 500MB storage, unlimited API requests
4. Real-time subscriptions (future feature: live updates across tabs)

This module wraps all Supabase operations into clean Python functions
that the rest of the app can call without knowing anything about SQL.
"""

from datetime import datetime, timedelta, timezone
import os

def get_user_supabase(token: str):
    """
    Creates a new Supabase client instance authenticated as the user.
    We must create a new instance per request to avoid race conditions
    where one user's token overwrites another's globally.
    """
    from supabase import create_client, ClientOptions
    import httpx
    
    url = os.environ.get('SUPABASE_URL')
    key = os.environ.get('SUPABASE_KEY')
    
    client = create_client(url, key, options=ClientOptions(postgrest_client_timeout=10))
    # Patch for IPv4
    ipv4_transport = httpx.HTTPTransport(local_address="0.0.0.0")
    client.postgrest.session = httpx.Client(
        base_url=f"{url}/rest/v1",
        headers=client.postgrest.session.headers,
        transport=ipv4_transport,
    )
    # Authenticate this client instance
    client.postgrest.auth(token)
    return client


def log_research_task(query, user_id, token):
    """
    Creates a new research task record in Supabase.

    Called at the START of a research pipeline. Creates a row with
    status='in_progress' so the frontend can show it immediately.

    Args:
        query: The user's research question
        user_id: The authenticated user's ID
        token: The user's JWT string

    Returns:
        The created record (dict) including its UUID

    WHY we return the full record:
    The caller needs the generated UUID to update this record later
    when each agent completes its work.
    """
    supabase = get_user_supabase(token)

    data = {
        "query": query,
        "user_id": user_id,
        "status": "in_progress",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }

    result = supabase.table("research_tasks").insert(data).execute()
    return result.data[0] if result.data else None


def update_research_task(task_id, updates, token):
    """
    Updates an existing research task with new data.

    Called MULTIPLE TIMES during the pipeline:
    1. After Planner: updates sub_tasks field
    2. After Search: updates sources field
    3. After Analyzer: updates analysis field
    4. After Writer: updates report field and status='completed'

    Args:
        task_id: UUID of the research task
        updates: Dict of fields to update (e.g., {"status": "completed", "report": "..."})
        token: The user's JWT string

    WHY incremental updates:
    By updating after each agent, the frontend can show partial results.
    If the pipeline fails midway, we still have whatever data was collected.
    """
    supabase = get_user_supabase(token)

    updates["updated_at"] = datetime.now(timezone.utc).isoformat()

    result = (
        supabase.table("research_tasks")
        .update(updates)
        .eq("id", task_id)
        .execute()
    )
    return result.data[0] if result.data else None


def get_research_history(user_id, token, limit=20):
    """
    Fetches recent research tasks for a specific user, newest first.

    Used by the frontend's history sidebar to show past research sessions.

    Args:
        user_id: The authenticated user's ID
        token: The user's JWT string
        limit: Max number of records to return (default 20)

    WHY only select specific columns:
    The 'report' field can be very large (2000+ words). For the history
    list, we only need the query and status. The full report is loaded
    on-demand when the user clicks a specific item.
    """
    supabase = get_user_supabase(token)

    def fetch(columns):
        return (
            supabase.table("research_tasks")
            .select(columns)
            .eq("user_id", user_id)
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
        ).data

    try:
        return fetch("id, query, status, created_at, archived")
    except Exception:
        # Before migration 005 there is no archived column; keep history working.
        return fetch("id, query, status, created_at")


def set_archived(task_id, token, archived=True):
    """Archive or unarchive a report. RLS limits it to the owner; returns
    False if the report wasn't found or isn't theirs."""
    supabase = get_user_supabase(token)
    result = (supabase.table("research_tasks").update({"archived": archived})
              .eq("id", task_id).execute())
    return bool(result.data)


def delete_research(task_id, token):
    """Delete a report for good. RLS limits it to the owner."""
    supabase = get_user_supabase(token)
    result = supabase.table("research_tasks").delete().eq("id", task_id).execute()
    return bool(result.data)


def get_research_by_id(task_id, token):
    """
    Fetches a specific research task with ALL its data.

    Called when the user clicks a history item to view the full report.

    Args:
        task_id: UUID of the research task
        token: The user's JWT string

    Returns:
        Full record including report, sources, analysis, etc.
    """
    supabase = get_user_supabase(token)

    result = (
        supabase.table("research_tasks")
        .select("*")
        .eq("id", task_id)
        .single()
        .execute()
    )
    return result.data


def find_recent_report(user_id, query, token, max_age_hours=24):
    """Return this user's most recent completed report for the same question,
    if it is newer than `max_age_hours`, else None.

    WHY: a repeated question would otherwise spend a whole run's free-tier
    quota to produce the same report again. Matching is on the normalised
    question text (case and extra spaces ignored).
    """
    normalised = " ".join(query.lower().split())
    since = (datetime.now(timezone.utc) - timedelta(hours=max_age_hours)).isoformat()
    supabase = get_user_supabase(token)
    rows = (
        supabase.table("research_tasks")
        .select("id, query, report, analysis, created_at")
        .eq("user_id", user_id)
        .eq("status", "completed")
        .gte("created_at", since)
        .order("created_at", desc=True)
        .limit(50)
        .execute()
    ).data or []
    for row in rows:
        if " ".join((row.get("query") or "").lower().split()) == normalised and row.get("report"):
            return row
    return None


# ----- uploaded documents -----------------------------------------------------

def save_document(user_id, token, name, pages, chunks):
    """Store a document and its chunks (with embeddings, if any) for this user."""
    supabase = get_user_supabase(token)
    doc = (
        supabase.table("documents")
        .insert({"user_id": user_id, "name": name, "pages": pages, "chunks": len(chunks)})
        .execute()
    ).data[0]
    rows = [{"document_id": doc["id"], "user_id": user_id, "chunk_index": c["chunk_index"],
             "page": c["page"], "content": c["content"], "embedding": c.get("embedding")}
            for c in chunks]
    for i in range(0, len(rows), 200):          # batched inserts keep requests small
        supabase.table("document_chunks").insert(rows[i:i + 200]).execute()
    return doc


def list_documents(user_id, token):
    supabase = get_user_supabase(token)
    return (
        supabase.table("documents")
        .select("id, name, pages, chunks, created_at")
        .eq("user_id", user_id)
        .order("created_at", desc=True)
        .execute()
    ).data or []


def delete_document(document_id, token):
    """Chunks go with it (ON DELETE CASCADE). RLS limits this to the owner."""
    supabase = get_user_supabase(token)
    return supabase.table("documents").delete().eq("id", document_id).execute().data


def load_chunks(document_ids, token):
    """All chunks of the given documents the user owns, with the document name."""
    if not document_ids:
        return []
    supabase = get_user_supabase(token)
    docs = {d["id"]: d["name"] for d in (
        supabase.table("documents").select("id, name").in_("id", list(document_ids)).execute()
    ).data or []}
    if not docs:
        return []
    chunks = []
    for doc_id in docs:
        rows = (
            supabase.table("document_chunks")
            .select("document_id, chunk_index, page, content, embedding")
            .eq("document_id", doc_id)
            .order("chunk_index")
            .execute()
        ).data or []
        for r in rows:
            r["document_name"] = docs[doc_id]
        chunks.extend(rows)
    return chunks


def set_share(task_id, token, enabled=True):
    """Give a report a random share_id (or remove it). RLS means only the
    report's owner can update it; returns the share_id, or False if the
    report wasn't found or isn't theirs."""
    import uuid
    share_id = str(uuid.uuid4()) if enabled else None
    supabase = get_user_supabase(token)
    result = (supabase.table("research_tasks").update({"share_id": share_id})
              .eq("id", task_id).eq("status", "completed").execute())
    if not result.data:
        return False
    return share_id


def get_shared_report(share_id):
    """Read one shared report without logging in, through the SECURITY DEFINER
    function (see migrations/004_share_links.sql)."""
    from supabase import create_client, ClientOptions
    client = create_client(os.environ.get("SUPABASE_URL"), os.environ.get("SUPABASE_KEY"),
                           options=ClientOptions(postgrest_client_timeout=10))
    result = client.rpc("get_shared_report", {"p_share_id": share_id}).execute()
    return result.data[0] if result.data else None
