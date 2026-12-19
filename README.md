# 🔍 Multi-Agent Research Assistant

[![CI](https://github.com/Palakb273/multi-agent-research-assistant/actions/workflows/ci.yml/badge.svg)](https://github.com/Palakb273/multi-agent-research-assistant/actions/workflows/ci.yml)

Ask a research question and get back a cited, fact-checked report. A team of AI agents plans the research, searches the web in parallel, analyzes the sources, writes the report, checks every citation against its source, and re-researches the claims that don't hold up.

**Live demo:** https://multi-agent-research-assistant-seven.vercel.app

Built entirely on free tiers: Groq (LLMs), Tavily and DuckDuckGo (search), Supabase (auth and database), Render (API) and Vercel (frontend).

---

## ✨ Features

- **Agent graph with a self-correction loop:** the pipeline is a LangGraph state machine. A verifier checks each cited sentence against its source; if too many fail, a critic agent plans follow-up searches and the writer revises only the flagged sentences.
- **Grounded inline citations:** the writer may cite only the numbered sources it was given, and the References list is built in code from the search results, so every link is real. Unsupported citations are flagged in the report.
- **Parallel fan-out search across tools:** the planner returns a structured plan and picks sources per sub-question (web, Wikipedia, arXiv). Every query runs at the same time with no LLM in the loop, and each web result is replaced with the passage of the full page that best matches the query.
- **Research over your own PDFs (hybrid RAG):** upload PDFs and include them in a run. Passages are found with BM25 keyword search plus `bge-small` embeddings, merged with reciprocal rank fusion and reranked by a small cross-encoder, all running locally on CPU at no cost. They are cited like any other source.
- **Human in the loop:** optionally review the plan before searching. The graph pauses with LangGraph's `interrupt`, you edit the sub-questions and queries, and the run resumes from its checkpoint.
- **Saved-report reuse:** asking the same question again within 24 hours returns the saved report instantly instead of spending another run's quota.
- **Real-time progress over WebSockets:** watch each agent work, run several research tasks at once, switch between them, and cancel any run. Cancelling blocks every further model call for that run.
- **Model routing for free-tier limits:** planning, analysis and verification run on a smaller model and the final report on a larger one, since each model has its own daily quota. Short rate limits are retried; long ones fall back to the smaller model or fail fast with a clear message.
- **Charts from the data:** a small structured call extracts comparable numbers from the analysis and the frontend renders them with Chart.js.
- **Accounts and history:** Supabase Auth with Row Level Security, so users only ever see their own reports. Export to PDF or copy as Markdown.

---

## 📐 Architecture

```mermaid
graph TD
    START([question]) --> plan
    plan[Planner<br/>structured plan] --> review{{Optional plan review<br/>interrupt / resume}}
    review --> search[Parallel search<br/>web, Wikipedia, arXiv, your PDFs]
    search --> analyze[Analyzer<br/>insights + chart data]
    analyze --> write[Writer<br/>cites numbered sources]
    write --> verify[Verifier<br/>checks each citation]
    verify -->|enough support| finalize[Finalize<br/>links + real References]
    verify -->|too many unsupported| critic[Critic<br/>follow-up searches]
    critic --> revise[Writer revises<br/>flagged sentences only]
    critic -->|no queries| finalize
    revise --> verify
    finalize --> END([report])
```

The graph is defined in [`backend/graph.py`](backend/graph.py). Each node reads the shared `ResearchState` and returns only the fields it changes; the routing functions hold the loop's exit conditions in one place. The critic loop is capped at one round to stay within free-tier quotas, and if it fails the verified first draft is kept.

**Request flow:** the React app opens a WebSocket to FastAPI and sends the user's Supabase token in the first message (browsers can't set headers on a WebSocket). The backend verifies the token, runs the graph, streams each agent's progress back, and saves the result to Supabase under the user's own RLS policy.

---

## 📊 Benchmarks

Measured with [`evals/run_baseline.py`](evals/run_baseline.py) on questions from [`evals/questions.json`](evals/questions.json). Each of the 20 questions lists 3 key facts a good answer should cover. The benchmark records:

- **Citation precision:** the share of cited sentences that the verifier finds supported by their source (faithfulness).
- **Key-fact coverage:** the share of expected facts the report covers, graded by an LLM judge ([`evals/judge.py`](evals/judge.py)).
- **Latency, tokens per run and per agent step, sources and chart rate.**

Every run also records a **trace**: one span per graph step with its start time, duration and tokens. The report shows it as a "Run details" timeline and it is saved with the report (run [`backend/migrations/003_trace.sql`](backend/migrations/003_trace.sql) on an existing database).

A manual [quality-gate workflow](.github/workflows/quality-gate.yml) runs the benchmark on real models and fails if success rate, citation precision or coverage fall below [`evals/thresholds.json`](evals/thresholds.json); run it before merging a prompt or model change (it needs `GROQ_API_KEY` and `TAVILY_API_KEY` as repository secrets).

| | Before | After |
|---|---|---|
| Median time per report | 157 s | 31 s (parallel search) |
| Search step | ~55 s (agent loop) | ~2 s (parallel fan-out) |
| Tokens per report | ~70k | ~20k |
| Citation precision (share of cited sentences supported by their source) | 29% | 64%, then **81%** with page reading and source excerpts |

**Latest full-pipeline run** (2 questions, all agents including verifier, critic and judge; verifier and judge on the 20b model):

| Metric | Result |
|---|---|
| Success rate | 2/2 |
| Median / slowest time per report | 129 s / 152 s |
| Citation precision | 81% (46 of 57 cited sentences supported) |
| Key-fact coverage (LLM judge) | 80% |
| Sources per report | ~20 |
| Tokens per report | ~33k: analyze 12.6k, verify 10.3k, write 6.2k, revise 2.2k, plan 1.3k, critic 0.3k |

The critic loop ran on one of the two questions and rewrote only the flagged sentences. Two questions is a small sample; run `python -m evals.run_baseline --limit 5` for a wider check. The 120b model allows only 100 requests a day on Groq's free tier, so the verifier and judge use the 20b model and 120b is kept for the Writer.

---

## 🛠️ Tech stack

| Layer | Tools |
|---|---|
| Agents and orchestration | LangGraph, CrewAI agents, Groq (`gpt-oss-20b`, `gpt-oss-120b`) |
| Search and retrieval | Tavily, DuckDuckGo fallback (`ddgs`), Wikipedia, arXiv, Trafilatura page reader |
| Documents (RAG) | pypdf, rank-bm25, fastembed (`bge-small-en-v1.5`, ONNX), FlashRank reranker |
| Backend | FastAPI, WebSockets, Pydantic |
| Auth and data | Supabase Auth, PostgreSQL with Row Level Security |
| Frontend | React 18, Vite, Chart.js, react-markdown |
| Hosting | Render (API), Vercel (frontend) |

---

## ⚡ Run it locally

You need Python 3.10–3.12, Node.js 18+, and free accounts at [Groq](https://console.groq.com), [Tavily](https://tavily.com) and [Supabase](https://supabase.com).

**1. Database.** In your Supabase project, open the SQL Editor, paste [`backend/supabase_schema.sql`](backend/supabase_schema.sql) and run it. (Upgrading an existing project? Run [`backend/migrations/002_documents.sql`](backend/migrations/002_documents.sql) for document uploads.)

**2. Backend.**
```bash
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env             # then fill in your keys
uvicorn backend.main:app --reload
```
The API runs on http://localhost:8000 (docs at `/docs`).

**3. Frontend.**
```bash
cd frontend
npm install
cp .env.example .env             # Supabase URL and publishable key
npm run dev
```
The app runs on http://localhost:5173.

**Or with Docker** (backend and frontend together, after filling in both `.env` files):
```bash
docker compose --env-file frontend/.env up --build
```
The app runs on http://localhost:5173 and the API on http://localhost:8000. The backend image runs as a non-root user and has a health check.

**Use it from an MCP client.** [`backend/mcp_server.py`](backend/mcp_server.py) exposes the agents over the Model Context Protocol, so AI assistants and editors such as Cursor or VS Code can call them as tools:
- `research(question)`: the full pipeline, returning a cited, verified Markdown report.
- `search_sources(question)`: parallel web, Wikipedia and arXiv search only, fast and using no LLM quota.

Add it to your client's MCP config (paths are examples):
```json
{
  "mcpServers": {
    "research-assistant": {
      "command": "C:/path/to/multi-agent-research-assistant/.venv/Scripts/python.exe",
      "args": ["-m", "backend.mcp_server"],
      "cwd": "C:/path/to/multi-agent-research-assistant"
    }
  }
}
```
It reads `GROQ_API_KEY` and `TAVILY_API_KEY` from `.env`; MCP runs are local and not saved to any user's history.

**4. Tests.**
```bash
pip install -r requirements-dev.txt
pytest -q
```
The tests replace every agent with a scripted fake, so they run in seconds with no API keys. They cover the critic loop (revise, skip, and keep the draft when revision fails), cancellation, citation checks, saved-report reuse, auth, CORS and WebSocket input checks. GitHub Actions runs them and builds the frontend on every push.

**5. Benchmark (optional).**
```bash
python -m evals.run_baseline --limit 3
```

### Environment variables

| Variable | Where | Purpose |
|---|---|---|
| `GROQ_API_KEY` | backend | LLM calls |
| `GROQ_MODEL`, `GROQ_MODEL_FAST` | backend (optional) | Writer model, and the model for the other agents |
| `TAVILY_API_KEY` | backend | Web search (DuckDuckGo is used if it fails) |
| `SUPABASE_URL`, `SUPABASE_KEY` | backend | Token checks and saving reports |
| `ALLOWED_ORIGINS` | backend | Comma-separated frontend URLs allowed by CORS |
| `ENABLE_EMBEDDINGS` | backend (optional) | `false` uses BM25 + reranking only for documents, saving ~175 MB of memory on small hosts |
| `CONTACT_URL` | backend (optional) | Contact URL sent to Wikipedia, which requires clients to identify themselves |
| `VITE_SUPABASE_URL`, `VITE_SUPABASE_ANON_KEY` | frontend | Sign-in |
| `VITE_API_URL` | frontend | Backend URL |

---

## 📂 Project structure

```
backend/
  graph.py              LangGraph state machine: nodes, routers, ResearchState
  crew.py               Runs one agent step: retries, rate-limit fallback, cancellation
  main.py               FastAPI app: WebSocket and SSE endpoints, auth, CORS
  config.py             Settings and per-agent model routing
  agents/               Planner, analyzer, writer and critic prompts
  tools/
    parallel_search.py  Fan-out and follow-up search
    web_search.py       Tavily with DuckDuckGo fallback
    citations.py        Claim extraction, verifier, References builder
    research_tools.py   Wikipedia, arXiv, full-page reader, passage selection
  rag/
    documents.py        PDF text extraction and chunking
    retrieval.py        Hybrid search: BM25 + embeddings, rank fusion, reranking
  migrations/           SQL to upgrade an existing database
  supabase_client.py    Per-user database access under RLS
  supabase_schema.sql   Table, indexes and RLS policies
frontend/src/
  App.jsx               Runs, WebSockets, history
  components/           Agent progress, report viewer, charts, sidebar, auth
tests/                  Fast tests with scripted fake agents (run in CI)
evals/
  questions.json        Benchmark questions
  run_baseline.py       Latency, tokens, sources, citation precision
```

---

## 🔒 Security

- Every API and WebSocket request is authenticated with the user's Supabase token; database calls run as that user, so Row Level Security limits them to their own rows.
- CORS accepts only the configured frontend origins.
- **Runs survive a closed tab:** if the browser disconnects (refresh, closed laptop, lost connection) without cancelling, the run finishes in the background and its report appears in history; only Cancel stops it. Limitation: runs live in the server process, so a server restart still loses an unfinished run. A durable queue (a worker plus Redis, or a Postgres checkpointer to resume from the last step) would fix that, but needs a paid worker on the current host.
- **Report types** ([`backend/templates.py`](backend/templates.py)): general research, market analysis, literature review, comparison or policy brief. Each one adds a planning focus and a fixed section structure for the report.
- **Share links:** a report is shared through a random link (`/share/<id>`). Anonymous users can read only that report, through a `SECURITY DEFINER` function that returns the public fields; there is no policy letting them query the table, so shared reports can't be listed. The owner can turn a link off (run [`backend/migrations/004_share_links.sql`](backend/migrations/004_share_links.sql) on an existing database).
- **Prompt-injection defence** ([`backend/tools/safety.py`](backend/tools/safety.py)): web pages and PDFs are untrusted. Sentences that address an AI with instructions are removed, fake prompt markup is stripped, every source is wrapped in `<source>` tags that agents are told to treat as data only, and the final report loses any image, HTML or link that doesn't point at a real source (blocking redirection and image-based data leaks). Cleaned sources are counted and shown to the user. The pattern filter is a heuristic; the tagging and output check limit what gets past it.
- Secrets live in environment variables; `.env` files are git-ignored.
