"""
config.py — Centralized Configuration
======================================
WHY THIS FILE EXISTS:
Every module in the app needs access to API keys and service clients.
Instead of scattering os.getenv() calls everywhere, we load everything
ONCE here and export ready-to-use clients. If you ever need to change
the LLM model, switch search providers, or update credentials, you
only touch this single file.
"""

import os
from dotenv import load_dotenv

# Load .env file from root directory
# WHY: python-dotenv reads the .env file and injects key-value pairs into os.environ, so the rest of our app can access them securely without hardcoding secrets in source code.
load_dotenv()

# WHY these OpenAI-compatible env vars:
# CrewAI v1.9+ internally uses OpenAI for its manager LLM and various internal operations. Rather than fighting this, we REDIRECT those calls to Groq's OpenAI-compatible API endpoint. Groq supports the exact same API format as OpenAI, so setting these variables makes
# CrewAI think it's talking to OpenAI — but it's actually using Groq.
# This is the officially recommended approach from the CrewAI community.
# IMPORTANT: We set BOTH OPENAI_API_BASE and OPENAI_BASE_URL because:
# - Older openai library versions use OPENAI_API_BASE
# - Newer openai v1+ uses OPENAI_BASE_URL
groq_key = os.getenv("GROQ_API_KEY", "")
if groq_key and not os.getenv("OPENAI_API_KEY"):
    os.environ["OPENAI_API_KEY"] = groq_key
    os.environ["OPENAI_API_BASE"] = "https://api.groq.com/openai/v1"
    os.environ["OPENAI_BASE_URL"] = "https://api.groq.com/openai/v1"
    os.environ["OPENAI_MODEL_NAME"] = "llama-3.3-70b-versatile"

# ─── API Keys ───────────────────────────────────────────────
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY")
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")

ALLOWED_ORIGINS = [
    o.strip()
    for o in os.getenv("ALLOWED_ORIGINS", "http://localhost:5173").split(",")
    if o.strip()
]

# ─── LLM Configuration ─────────────────────────────────────
# CrewAI 1.x only accepts its own LLM class (LangChain chat models are rejected)
# and has no native Groq provider. Groq's API is OpenAI-compatible, so we use
# CrewAI's OpenAI provider pointed at Groq's base URL.
# Providers retire models (Groq dropped llama-3.3-70b-versatile), so the model is
# configurable. The leading "openai/" selects CrewAI's provider; the rest is
# Groq's model id. List what your key can use: GET {GROQ_BASE_URL}/models
GROQ_BASE_URL = "https://api.groq.com/openai/v1"

# Model routing: each Groq model has its own free daily token quota, so routine
# steps use a smaller model and only the final report uses the large one.
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")           # writer
GROQ_MODEL_FAST = os.getenv("GROQ_MODEL_FAST", "openai/gpt-oss-20b")  # planner, search, analyzer
ROLE_MODELS = {
    "planner": GROQ_MODEL_FAST,
    "search": GROQ_MODEL_FAST,
    "analyzer": GROQ_MODEL_FAST,
    "writer": GROQ_MODEL,
    # The 20b model judged slightly more strictly than 120b (3 of 16 citations
    # in one comparison), but 120b allows only 100 requests a day on the free
    # tier, about 10 reports. The verifier runs several batches per report, so
    # it uses 20b (1,000 a day) and 120b is kept for the Writer.
    "verifier": GROQ_MODEL_FAST,
    "critic": GROQ_MODEL_FAST,
}

# gpt-oss models write hidden reasoning before answering, and those tokens count
# against the daily quota. Short, structured jobs (a plan, yes/no verdicts,
# search queries) don't need much of it; analysis and writing keep the default.
ROLE_REASONING = {"planner": "low", "verifier": "low", "critic": "low"}

def get_llm(role: str = "writer"):
    """
    Returns a new LLM for an agent role.
    WHY a new instance per agent: CrewAI keeps token counters on the LLM object,
    so a shared instance would report every run's tokens added together.
    WHY lazy: creating it at import time would crash if GROQ_API_KEY isn't set.
    """
    if not GROQ_API_KEY:
        raise ValueError(
            "GROQ_API_KEY must be set in .env file. "
            "Get it free at https://console.groq.com"
        )
    from crewai import LLM
    return LLM(
        model=f"openai/{ROLE_MODELS.get(role, GROQ_MODEL)}",
        api_key=GROQ_API_KEY,
        base_url=GROQ_BASE_URL,
        temperature=0.7,
        reasoning_effort=ROLE_REASONING.get(role),
        # The client retries a single rate-limited call after the wait Groq
        # asks for (up to 60s), so an agent keeps its progress instead of
        # restarting its step. Longer (daily) limits are handled in crew.py.
        max_retries=4,
    )

# ─── Supabase Client ───────────────────────────────────────
# WHY lazy initialization:
# We don't want to crash on import if keys aren't set yet (e.g. during
# frontend-only development). We initialize only when actually needed.
_supabase_client = None

def get_supabase_client():
    """
    Returns a singleton Supabase client.
    WHY singleton: We only need one connection to Supabase throughout
    the app's lifetime. Creating multiple clients wastes resources.

    WHY custom httpx transport with local_address='0.0.0.0':
    Python's httpx library (used by supabase-py) prefers IPv6 by default.
    On networks where IPv6 doesn't route properly (e.g. NAT64 addresses),
    this causes connections to hang/timeout indefinitely. Binding to
    '0.0.0.0' forces IPv4, which resolves the issue.
    """
    global _supabase_client
    if _supabase_client is None:
        if not SUPABASE_URL or not SUPABASE_KEY:
            raise ValueError(
                "SUPABASE_URL and SUPABASE_KEY must be set in .env file. "
                "Get these from your Supabase project settings."
            )
        from supabase import create_client, ClientOptions
        import httpx

        # Force IPv4 to avoid IPv6 routing issues
        _supabase_client = create_client(
            SUPABASE_URL,
            SUPABASE_KEY,
            options=ClientOptions(
                postgrest_client_timeout=10,
            ),
        )
        # Patch the underlying httpx client to force IPv4
        ipv4_transport = httpx.HTTPTransport(local_address="0.0.0.0")
        _supabase_client.postgrest.session = httpx.Client(
            base_url=f"{SUPABASE_URL}/rest/v1",
            headers=_supabase_client.postgrest.session.headers,
            transport=ipv4_transport,
        )
    return _supabase_client
