# PactAI — AI Contract Analysis & Chat

PactAI is an AI-powered contract analysis assistant. Users create an account, upload PDF contracts, ask questions about clauses, parties, payment terms, dates, or obligations, and receive evidence-grounded answers with contract filenames and page references. Every user has a private Dashboard, private Contract Library, and private Chats.

---

## Features

- **Multi-User Authentication** — email + password registration and login with bcrypt hashing and JWT bearer tokens. Every user has isolated data.
- **Private Contract Library** — upload PDFs; each user can only see, query, download, and delete their own contracts.
- **Evidence-grounded RAG** — answers generated only from retrieved contract chunks, citing filename and page.
- **Three-branch intelligent routing** — `none` (chit-chat), `general` (legal/contract knowledge), `contract` (retrieval).
- **Dynamic Top-K Retrieval** — LLM decides chunks per contract (2–5).
- **Token-by-token streaming** — assistant answers stream via SSE, authenticated with the Bearer token.
- **Contract Dashboard** — total contracts, renewals & expiry, payment milestones, upload/download/delete.
- **Chat Management** — create, rename, delete chats; persistent history per user.
- **PDF upload from Dashboard or Chat** — attach PDFs in either place.
- **Dark glassmorphic UI** — Vite + React frontend, purple/pink theme, custom leaf brand icon.

---

## Tech Stack

| Layer | Technology |
|---|---|
| **Frontend** | Vite + React (JavaScript), ReactMarkdown |
| **Frontend Host** | Vercel |
| **Backend API** | FastAPI + Uvicorn |
| **Backend Host** | Render |
| **Authentication** | Email + password (passlib bcrypt), JWT (python-jose, HS256) |
| **Orchestration** | LangGraph (routed state graph) |
| **Chat LLM** | Google Gemini `gemini-3.1-flash-lite` |
| **Title / Classifier LLM** | Groq `openai/gpt-oss-120b` |
| **Contract Selector / Top-K LLM** | Gemini `gemini-3.1-flash-lite` |
| **Embeddings** | Google `models/gemini-embedding-001` (768 dimensions) |
| **Vector Store** | Pinecone Starter (index `pactai-contracts`, 768-dim, cosine) |
| **Relational Database** | Neon Postgres (`DATABASE_URL`) |
| **PDF Storage** | Supabase Storage (bucket `contracts`) |
| **PDF Loading** | PyPDFLoader + RecursiveCharacterTextSplitter (chunk 1200, overlap 250) |

---

## Deployment Architecture

```mermaid
flowchart TD
    U["User Browser"]
    V["Vercel Frontend<br/>https://pactai.vercel.app"]
    R["Render Backend<br/>https://pactai-api.onrender.com"]
    N[("Neon Postgres<br/>users · chats · messages<br/>contracts · payments")]
    P[("Pinecone Starter<br/>index: pactai-contracts<br/>namespace: user_id_file_hash")]
    S[("Supabase Storage<br/>bucket: contracts<br/>key: user_id/file_hash/filename")]

    U -->|HTTPS| V
    V -->|"HTTPS + Bearer JWT<br/>/auth, /chats, /contracts, /dashboard"| R
    R --> N
    R --> P
    R --> S
```

- **Frontend (Vercel):** serves the React build; `VITE_API_URL` points to the Render backend.
- **Backend (Render):** runs `uvicorn main:app --host 0.0.0.0 --port $PORT` with Python 3.11.7 set via `PYTHON_VERSION`.
- **Neon Postgres:** stores users, chats, messages, contracts, and contract_payments.
- **Pinecone Starter:** stores embeddings under user-scoped namespaces (`<user_id>_<file_hash>`).
- **Supabase Storage:** stores uploaded PDFs under `<user_id>/<file_hash>/<filename>` in the private `contracts` bucket.
- **Auth:** JWT issued by `/auth/login` / `/auth/register`, sent as `Authorization: Bearer <token>` on every request (including SSE streaming and file upload/download).

### Free-tier notes

- Render free Web Services **spin down after inactivity**; the first request after sleep may take ~50–60 seconds. Subsequent requests are fast.
- Vercel's **frontend does not sleep**.
- `CORS_ORIGINS` in `main.py` must include the exact Vercel URL (no trailing slash).

---

## 1. High-Level System Architecture

```mermaid
flowchart TD
    A["React Frontend<br/>Vite + React<br/><br/>Login / Register • Logout<br/>Dashboard • Chat<br/>Contracts • Payments • Renewals<br/>Upload • Search • Download • Delete<br/>Chat history • Streaming • PDF attach"]

    B["FastAPI Backend<br/>main.py<br/><br/>REST API • JSON • SSE<br/>JWT auth middleware<br/>PDF multipart uploads<br/>Auth • Chat • Contract • Dashboard endpoints"]

    AU["auth.py<br/>bcrypt password hashing<br/>JWT create/decode<br/>get_current_user dependency"]

    C["PDF Ingestion<br/>uploads.py<br/><br/>SHA-256 • PDF processing<br/>Gemini embeddings • Pinecone indexing<br/>user-scoped namespaces"]

    D["Chat & RAG Orchestration<br/>backend.py + LangGraph<br/><br/>Query routing • Contract selection<br/>Retrieval • Answer generation<br/>user_id in ChatState"]

    S[("Supabase Storage<br/>bucket: contracts<br/>key: user_id/file_hash/filename")]

    F[("Pinecone<br/>Index: pactai-contracts<br/>Namespace: user_id_file_hash<br/>768 dimensions • Cosine")]

    G[("Neon PostgreSQL<br/>users • chats • messages<br/>contracts • contract_payments")]

    A <-->|"HTTP / JSON / SSE<br/>Authorization: Bearer token"| B
    B <-->|"verify token"| AU
    B -->|"PDF upload"| C
    B -->|"Chat requests"| D

    AU <-->|"lookup user"| G
    C -->|"Save uploaded PDF"| S
    C -->|"Store user-scoped vectors"| F
    C -->|"Save contract and payment data"| G

    D <-->|"Read/write user-scoped data"| G
    D -->|"Retrieve user-scoped contract chunks"| F
```

---

## 2. Authentication & Multi-User Isolation

```mermaid
flowchart TD
    A[User submits email + password] --> B{Login or Register?}

    B -- Register --> C[Check email uniqueness]
    C --> D[Hash password with bcrypt]
    D --> E[Create user in Neon]
    E --> F[Issue JWT with user_id sub]
    F --> G[Return access_token + user]

    B -- Login --> H[Lookup user by email]
    H --> I{Password verifies?}
    I -- No --> J[401 Invalid credentials]
    I -- Yes --> F

    G --> K[React stores token in localStorage]
    J --> L[Show error on Login screen]

    K --> M[Every API request sends<br/>Authorization: Bearer token]
    M --> N[get_current_user dependency decodes token]
    N --> O{User exists?}
    O -- No --> P[401 Not authenticated]
    O -- Yes --> Q[Route runs scoped to user_id]
```

| Resource | Isolation mechanism |
|---|---|
| Chats & messages | `chats.user_id` FK; every query filters by `user_id` |
| Contracts & payments | `contracts.user_id` FK; unique `(user_id, file_hash)` |
| Pinecone vectors | Namespace `<user_id>_<file_hash>` per contract |
| Supabase PDFs | Key `<user_id>/<file_hash>/<filename>` |
| Downloads / deletes | Ownership checked before serving or deleting |
| Unauthenticated access | Any protected route returns `401` |

---

## 3. PDF Ingestion Pipeline (User-Scoped)

```mermaid
flowchart TD
    A[User uploads PDF] --> B[POST /contracts/upload with Bearer token]
    B --> C[get_current_user extracts user_id]
    C --> D[process_uploaded_pdf user_id, filename, bytes]
    D --> E[Calculate SHA-256 hash]
    E --> F{Contract already exists for this user?}

    F -- Yes --> G[Verify status ready and reuse namespace]
    F -- No --> H[Upload PDF to Supabase Storage]
    H --> I[Create Neon contract row with user_id]
    I --> J["Temp file: load and split PDF<br/>Chunk: 1200 | Overlap: 250"]
    J --> K[Generate Gemini embeddings 768-dim]
    K --> L[Upsert to Pinecone<br/>Namespace: user_id_file_hash]
    L --> M[Extract dates, renewals, payments]
    M --> N[Save payment details to Neon]
    N --> O[Set contract status ready]

    G --> P[Return upload result]
    O --> P
```

---

## 4. LangGraph Routing & RAG — Non-Streaming

```mermaid
flowchart TD
    A[User message with Bearer token] --> B[FastAPI verifies user and saves message]
    B --> C[backend.get_response history, chat_id, user_id]
    C --> D[LangGraph ChatState with user_id]
    D --> E[Classify query<br/>Groq + structured output]

    E -->|general| F[Normal LLM response]
    E -->|none| G[Fixed miscellaneous response]
    E -->|contract| H[Identify user's ready contracts<br/>Gemini]

    H --> I[Resolve Pinecone namespaces for this user]
    I --> J[Determine dynamic Top-K 2–5]
    J --> K["Retrieve and filter chunks<br/>Threshold 0.78 | Max 6"]
    K --> L[Build RAG prompt]
    L --> M[Generate grounded answer]

    F --> N[Normalize response]
    G --> N
    M --> N
    N --> O[Save assistant response to Neon]
    O --> P[Return chat response]
```

---

## 5. Streaming Path — Server-Sent Events (SSE)

```mermaid
flowchart TD
    A[React Chat sends message via apiStream] --> B[POST /messages/stream with Bearer token]
    B --> C[Verify user, save message, load history]
    C --> D[Classify query with Groq]

    D -->|none| E[Emit fixed response]
    D -->|general| F[Stream Gemini response]
    D -->|contract| G[Select user's contracts and namespaces]
    G --> H[Determine dynamic Top-K]
    H --> I[Retrieve chunks from Pinecone]
    I --> J[Build RAG prompt]
    J --> K[Stream Gemini answer]

    E --> L[Emit SSE token events]
    F --> L
    K --> L
    L --> M[React updates assistant bubble]
    M --> N[Normalize and save response to Neon]
    N --> O[Emit SSE done event]
```

---

## 6. Retrieval & Ranking

```mermaid
flowchart TD
    A[Query + selected user contracts] --> B[Search each user-scoped namespace]
    B --> C[Retrieve Top-K chunks per contract]
    C --> D{Score >= 0.78?}
    D -- No --> E[Discard chunk]
    D -- Yes --> F[Attach source metadata]
    E --> G[Combine remaining chunks]
    F --> G
    G --> H[Sort by relevance score]
    H --> I[Return top 6 chunks]
```

**Retrieval settings**

| Setting | Value |
|---|---|
| Dynamic Top-K per contract | 2–5 |
| Relevance threshold | 0.78 |
| Maximum final chunks | 6 |
| Vector database | Pinecone Starter |
| Namespace format | `<user_id>_<file_hash>` |

---

## Environment Variables

### Backend (Render → Environment)

| Key | Purpose |
|---|---|
| `GOOGLE_API_KEY` | Gemini chat + embeddings |
| `GROQ_API_KEY` | Classifier / title LLM |
| `DATABASE_URL` | Neon Postgres pooled connection |
| `PINECONE_API_KEY` | Pinecone Starter |
| `JWT_SECRET` | JWT signing secret (long random string) |
| `JWT_ALGORITHM` | `HS256` |
| `JWT_EXPIRE_MINUTES` | `10080` (7 days) |
| `SUPABASE_URL` | Supabase Project URL |
| `SUPABASE_SERVICE_KEY` | Supabase service role / secret key |
| `SUPABASE_BUCKET` | `contracts` |
| `PYTHON_VERSION` | `3.11.7` (required — `langchain-pinecone==0.3.0` does not support Python 3.14) |

### Frontend (Vercel → Environment)

| Key | Value |
|---|---|
| `VITE_API_URL` | `https://pactai-api.onrender.com` |

---

## Local Development

### Terminal 1 — FastAPI

```powershell
cd E:\PROJECTS\ContractGaurd
.venv\Scripts\activate
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

### Terminal 2 — React

```powershell
cd E:\PROJECTS\ContractGaurd\frontend-react
npm install
npm run dev
```

Open `http://localhost:5173`. API docs at `http://localhost:8000/docs`.

---

## API Endpoints

### Auth (public except `/auth/me`)

| Method | Path | Description |
|---|---|---|
| POST | `/auth/register` | Create account → `access_token` + `user` |
| POST | `/auth/login` | Login → `access_token` + `user` |
| GET | `/auth/me` | Current user *(requires token)* |
| GET | `/health` | Health check |

### Protected *(require `Authorization: Bearer <token>`)*

| Method | Path | Description |
|---|---|---|
| GET | `/chats` | List current user's chats |
| POST | `/chats` | Create chat |
| GET | `/chats/{chat_id}` | Get one chat |
| PATCH | `/chats/{chat_id}` | Rename chat |
| DELETE | `/chats/{chat_id}` | Delete chat + messages |
| GET | `/chats/{chat_id}/messages` | Message history |
| POST | `/chats/{chat_id}/messages` | Send message (non-streaming) |
| POST | `/chats/{chat_id}/messages/stream` | Send message (SSE streaming) |
| GET | `/contracts` | List current user's contracts |
| POST | `/contracts/upload` | Upload a PDF |
| GET | `/contracts/{contract_id}/download` | Download PDF from Supabase |
| DELETE | `/contracts/{contract_id}` | Delete contract (Neon + Pinecone + Supabase) |
| GET | `/dashboard/summary` | Dashboard payload |

---

## Configuration & Thresholds

| Setting | Value | Notes |
|---|---|---|
| `MAX_TOTAL_CHUNKS` | `6` | Total chunks returned across all contracts |
| `MIN_K_PER_CONTRACT` | `2` | Dynamic top-K lower bound |
| `MAX_K_PER_CONTRACT` | `5` | Dynamic top-K upper bound |
| `SIMILARITY_SCORE_THRESHOLD` | `0.78` | Pinecone cosine threshold (relevant ~0.82, irrelevant ~0.76) |
| Chunk size / overlap | `1200` / `250` | RecursiveCharacterTextSplitter |
| Embedding dimension | `768` | `gemini-embedding-001` with `output_dimensionality=768` |
| Pinecone index | `pactai-contracts` | 768-dim, cosine, AWS `us-east-1` |
| Pinecone namespace | `<user_id>_<file_hash>` | One namespace per user-contract pair |
| JWT expiry | `10080` min (7 days) | `JWT_EXPIRE_MINUTES` |

---

## Testing Checklist

### Deployed app smoke test

1. Open the Vercel URL → Login screen appears.
2. Register a fresh user → Dashboard loads, name in top-right.
3. Upload a PDF → green notice, Total Contracts increments, payments/renewals appear.
4. Chat → create chat → `Who are the parties in <file>?` → streamed grounded answer with citations.
5. Click filename → PDF downloads (from Supabase).
6. Delete contract → removed from Dashboard, Neon, Pinecone, Supabase.
7. Logout → Login again → data persists.

### Auth & isolation

- `GET /chats` without token → `401`.
- Register User A → upload → create chat.
- Register User B → B's Dashboard empty, B's `/chats` empty.
- B cannot access A's chat or contract → `404`.
- A's Pinecone namespace starts with `<A_user_id>_`.
- A's Supabase objects start with `<A_user_id>/`.

### Routing branches

| Prompt | Expected branch | Expected behavior |
|---|---|---|
| `Tell me a joke` | `none` | Fixed miscellaneous message, instant |
| `What is consideration in contract law?` | `general` | General legal explanation, no citations |
| `Who are the parties in pact 2.pdf?` | `contract` | Grounded answer citing pact 2.pdf page 1, streamed |
| `Compare payment terms in pact 2.pdf and pact 3.pdf.` | `contract` | Grounded comparison citing both, streamed |

---

## Known Notes & Limitations

- **Token storage** — JWT is stored in `localStorage` (`pactai.token`) for simplicity. For production hardening, consider HttpOnly cookies.
- **Render cold start** — free tier spins down after 15 min inactivity; first request may take ~50–60s.
- **CORS** — `CORS_ORIGINS` in `main.py` must list the exact Vercel URL (no trailing slash).
- **Python version on Render** — must be set via `PYTHON_VERSION=3.11.7` environment variable; `langchain-pinecone==0.3.0` requires Python `<3.14`. `runtime.txt` is ignored by Render; `.python-version` or the env var works.
- **Generic legal disclaimer** — Gemini appends a short disclaimer to legal/contract answers; can be softened in `rag/prompts.py`.
- **Classifier boundary** — queries referring to a contract without `.pdf` may occasionally be classified as `general`; mentioning the filename routes reliably to `contract`.