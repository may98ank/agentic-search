# CIIR Assesment

## Approach

The system turns a **topic query** (e.g. companies, places, tools) into a **structured table of entities** with **source-grounded** fields. The pipeline is:

1. **Plan** — Infer a coarse entity type from the query and build one or two web search strings.  
2. **Search** — Call **SerpAPI** (Google organic results), dedupe URLs, keep the top `TOP_K_URLS`.  
3. **Fetch** — Download those pages concurrently, extract readable text (**trafilatura**, **BeautifulSoup** fallback), within a time budget.  
4. **Evidence** — Combine search snippets and page excerpts into labeled **evidence** records with stable ids.  
5. **Extract** — A **large language model** fills a JSON schema: each attribute cites an `evidence_id` and includes `source_url` / `source_text` where possible. Evidence can be processed in **parallel chunks**, with a **single full retry** if all chunks fail.  
6. **Rank & return** — Merge near-duplicate entities, score, truncate to `max_results`, return JSON (and a small web UI).


---

## Setup instructions

### Prerequisites

- **Python** 3.11+  
- **SerpAPI** key — required for search ([serpapi.com](https://serpapi.com/))  
- **OpenAI** or **Google Gemini** key — recommended for extraction; optional for a degraded heuristic-only mode  

### Install and configure

```bash
cd CIIR_Assesment
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
```

Edit `.env`: set `SERPAPI_API_KEY`, and `OPENAI_API_KEY` or `GEMINI_API_KEY`. Other variables (timeouts, `TOP_K_URLS`, cache TTLs) are described in `.env.example`. Do not commit `.env` (it is gitignored).

### Run

```bash
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

- Web UI: `http://127.0.0.1:8000/`  
- API: `POST /search` with JSON `{"query": "<string>", "max_results": <int>}` — see `http://127.0.0.1:8000/docs` for the full schema.

---

## Design decisions

| Area | Decision | Rationale |
|------|------------|-----------|
| Search | SerpAPI instead of a custom crawler | Fast to integrate; no index to build or maintain. |
| Text extraction | Trafilatura + HTML fallback | Good main-text extraction; handles messy pages better than raw HTML alone. |
| Grounding | JSON schema with `evidence_id` and attributed fields | Pushes the model to tie answers to retrieved text; easier to validate and debug than free-form output. |
| Latency | Cap URLs (`TOP_K_URLS`), page text length, fetch deadline, optional parallel LLM chunks | Keeps end-to-end time usable for an interactive demo. |
| Reliability | Heuristic fallback + batched LLM retry | Avoids empty responses when the LLM or chunk calls fail. |
| Deduplication | Merge by domain / normalized name before ranking | Reduces duplicate rows when the same entity appears across hits. |
| Caching | SQLite for pages and full query responses | Cuts repeat API cost while developing and for repeated queries. |
| Query planning | Lightweight keyword rules | Cheap; avoids a second LLM call just to plan the search. |

---

## Known limitations

- **Coverage** — Only top search results and partial page text are used; many relevant sources are never fetched.  
- **Search quality** — Output follows whatever Google/SerpAPI returns; vague or biased SERPs produce weak tables.  
- **HTML** — Paywalls, aggressive bot blocking, and heavy client-side rendering limit what can be read from a URL.  
- **Correctness** — Grounding reduces hallucinations but does **not** guarantee factual accuracy; the model can still misread evidence.  
- **Entity types** — Planning is rule-based; unusual queries may get the wrong coarse type or search phrasing.  
- **Cost & rate limits** — SerpAPI and LLM usage scale with traffic; parallel LLM calls can also hit timeouts if not tuned (`LLM_EXTRACT_PARALLELISM`, `LLM_TIMEOUT_MS`).
