# PactAI — AI Contract Analysis & Chat

PactAI is an AI-powered contract analysis assistant. Users create an account, upload PDF contracts, ask questions about clauses, parties, payment terms, dates, or obligations, and receive evidence-grounded answers with contract filenames and page references. Every user has a private Dashboard, private Contract Library, and private Chats. You can compare multiple contracts and track renewals, expiries, and payment milestones from your workspace.

## Features

* **Multi-User Authentication** — email + password registration and login with bcrypt password hashing and JWT bearer tokens (`Authorization: Bearer <token>`). Every user has isolated data.
* **Private Contract Library** — upload PDFs once; every chat for that user can search across their uploaded contracts. Another user cannot see, query, download, or delete them.
* **Evidence-grounded RAG** — answers are generated only from retrieved contract chunks, citing filename and page.
* **Three-branch intelligent routing** — automatically routes messages into chit-chat (`none`), general legal/contract knowledge (`general`), or contract-specific retrieval (`contract`).
* **Dynamic Top-K Retrieval** — an LLM decides how many chunks to fetch per contract (2–5) based on the question.
* **Token-by-token streaming** — assistant answers stream in real time via Server-Sent Events (SSE), authenticated with the Bearer token.
* **Contract Dashboard** — view total contracts, renewals & expiry dates, payment milestones, and upload/download/delete contracts.
* **Chat Management** — create, rename, delete chats; persistent conversation history stored per user.
* **PDF upload from Dashboard or Chat** — attach a PDF directly in chat or via the dashboard.
* **Dark glassmorphic UI** — modern Vite + React frontend with a purple/pink aesthetic and a custom leaf/feather brand icon.

## Tech Stack

| Layer | Technology |
| ----- | ----- |
| **Frontend** | Vite + React (JavaScript), ReactMarkdown |
| **Backend API** | FastAPI + Uvicorn |
| **Authentication** | Email + password (passlib bcrypt), JWT (python-jose, HS256) |
| **Orchestration** | LangGraph (routed state graph) |
| **Chat LLM** | Google Gemini `gemini-3.1-flash-lite` |
| **Title / Classifier LLM** | Groq `openai/gpt-oss-120b` |
| **Contract Selector / Top-K LLM** | Gemini `gemini-3.1-flash-lite` |
| **Embeddings** | Google `models/gemini-embedding-001` (768 dimensions) |
| **Vector Store** | Pinecone Starter (index `pactai-contracts`, 768-dim, cosine) |
| **Relational Database** | Neon Postgres (`DATABASE_URL`) |
| **PDF Loading** | PyPDFLoader + RecursiveCharacterTextSplitter (chunk 1200, overlap 250) |

# 1. PactAI — High-Level System Architecture

```mermaid
flowchart TD
    A["React Frontend<br/>Vite + React<br/><br/>Login / Register • Logout<br/>Dashboard • Chat<br/>Contracts • Payments • Renewals<br/>Upload • Search • Download • Delete<br/>Chat history • Streaming • PDF attach"]

    B["FastAPI Backend<br/>main.py<br/><br/>REST API • JSON • SSE<br/>JWT auth middleware<br/>PDF multipart uploads<br/>Auth • Chat • Contract • Dashboard endpoints"]

    AU["auth.py<br/>bcrypt password hashing<br/>JWT create/decode<br/>get_current_user dependency"]

    C["PDF Ingestion<br/>uploads.py<br/><br/>SHA-256 • PDF processing<br/>Gemini embeddings • Pinecone indexing<br/>user-scoped namespaces"]

    D["Chat & RAG Orchestration<br/>backend.py + LangGraph<br/><br/>Query routing • Contract selection<br/>Retrieval • Answer generation<br/>user_id in ChatState"]

    E["Local PDF Storage<br/>contract_library/contracts/{hash}/"]

    F[("Pinecone<br/>Index: pactai-contracts<br/>Namespace: {user_id}_{file_hash}<br/>768 dimensions • Cosine")]

    G[("Neon PostgreSQL<br/>users • chats • messages<br/>contracts • contract_payments")]

    A <-->|"HTTP / JSON / SSE<br/>Authorization: Bearer <token>"| B
    B <-->|"verify token"| AU
    B -->|"PDF upload"| C
    B -->|"Chat requests"| D

    AU <-->|"lookup user"| G
    C -->|"Save uploaded PDF"| E
    C -->|"Store user-scoped vectors"| F
    C -->|"Save contract and payment data"| G

    D <-->|"Read/write user-scoped data"| G
    D -->|"Retrieve user-scoped contract chunks"| F
```

## Main Components

| Component | Responsibility |
| ----- | ----- |
| **React Frontend** | Login/register screen, Dashboard, contract management, chat interface, token storage |
| **FastAPI (`main.py`)** | Auth endpoints, protected API endpoints, SSE streaming |
| **`auth.py`** | Password hashing, JWT creation/verification, `get_current_user` dependency |
| **`uploads.py`** | User-scoped PDF ingestion, duplicate detection, embedding, Pinecone indexing |
| **`backend.py` + LangGraph** | Query routing, RAG workflow, response generation (`user_id` in state) |
| **Local Storage** | Stores uploaded contract PDFs |
| **Pinecone** | Stores and retrieves contract embeddings, isolated per user namespace |
| **Neon PostgreSQL** | Stores users, chats, messages, contracts, payment records |

## Main API Groups

* **Health:** `/health`
* **Auth:** `/auth/register`, `/auth/login`, `/auth/me` *(public + protected)*
* **Chats:** `/chats`, `/chats/{id}`, `/chats/{id}/messages`, `/chats/{id}/messages/stream` *(protected)*
* **Contracts:** `/contracts`, `/contracts/upload`, `/contracts/{id}/download`, `/contracts/{id}` *(protected)*
* **Dashboard:** `/dashboard/summary` *(protected)*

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

**Isolation guarantees:**

| Resource | Isolation mechanism |
| ----- | ----- |
| Chats & messages | `chats.user_id` FK; every query filters by `user_id` |
| Contracts & payments | `contracts.user_id` FK; unique `(user_id, file_hash)` |
| Pinecone vectors | Namespace `<user_id>_<file_hash>` per contract |
| Downloads / deletes | Ownership checked before serving or deleting |
| Unauthenticated access | Any protected route returns `401` |

## 3. PDF Ingestion Pipeline (User-Scoped)

```mermaid
flowchart TD
    A[User uploads PDF] --> B[POST /contracts/upload with Bearer token]
    B --> C[get_current_user extracts user_id]
    C --> D[process_uploaded_pdf user_id, filename, bytes]
    D --> E[Calculate SHA-256 hash]
    E --> F{Contract already exists for this user?}

    F -- Yes --> G[Verify status ready and reuse namespace]
    F -- No --> H[Save PDF locally]
    H --> I[Create Neon contract row with user_id]
    I --> J["Load and split PDF<br/>Chunk: 1200 | Overlap: 250"]
    J --> K[Generate Gemini embeddings 768-dim]
    K --> L[Upsert to Pinecone<br/>Namespace: user_id_file_hash]
    L --> M[Extract dates, renewals, payments]
    M --> N[Save payment details to Neon]
    N --> O[Set contract status ready]

    G --> P[Return upload result]
    O --> P
```

**Output:** `document_id`, `filename`, `chunks_count`, `duplicate`, `extraction_error`.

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
| ----- | ----- |
| Dynamic Top-K per contract | 2–5 |
| Relevance threshold | 0.78 |
| Maximum final chunks | 6 |
| Vector database | Pinecone Starter |
| Namespace format | `<user_id>_<file_hash>` |

## Project Structure

```text
PactAI/
├── main.py                  # FastAPI app, auth + protected endpoints, SSE streaming
├── auth.py                  # Password hashing, JWT, get_current_user dependency
├── backend.py               # LangGraph graph (user_id in state), LLMs, extraction
├── database.py              # Neon Postgres data access (users, chats, messages, contracts, payments)
├── uploads.py               # User-scoped PDF ingestion pipeline
├── requirements.txt         # Python dependencies
├── .env.example             # Environment variable template
├── memory.md                # Internal project memory & architecture notes
├── rag/
│   ├── loader.py            # PyPDFLoader + RecursiveCharacterTextSplitter
│   ├── embeddings.py        # Gemini embeddings + Pinecone upsert/load
│   ├── retriever.py         # Cross-contract retrieval + threshold 0.78
│   ├── classifier.py        # Query classification, contract selection, dynamic top-K
│   └── prompts.py           # SYSTEM_PROMPT, build_prompt, formatting
├── contract_library/
│   └── contracts/<hash>/    # Local uploaded PDFs
└── frontend-react/
    ├── .env.local           # VITE_API_URL=http://localhost:8000
    ├── index.html           # Title PactAI + leaf favicon
    └── src/
        ├── api/client.js    # Fetch wrapper + Bearer token + 401 handling + SSE
        ├── pages/
        │   ├── Login.jsx    # Login / Register form
        │   ├── Dashboard.jsx # Cards, tables, upload/download/delete, quick-ask, AI orb
        │   └── Chat.jsx     # Conversations, streaming messages, markdown, PDF attach
        ├── App.jsx          # Auth gate, top navbar, routing, logout
        └── App.css          # Dark glassmorphic theme + auth styles
```

## Environment Variables

Create `.env` in the project root with:

```env
# AI model keys
GOOGLE_API_KEY=your_google_api_key_here
GROQ_API_KEY=your_groq_api_key_here

# Neon Postgres
DATABASE_URL=postgresql://user:password@host-pooler.region.aws.neon.tech/dbname?sslmode=require

# Pinecone Starter
PINECONE_API_KEY=your_pinecone_api_key_here

# JWT Auth
JWT_SECRET=your_random_long_secret_here
JWT_ALGORITHM=HS256
JWT_EXPIRE_MINUTES=10080
```

For the frontend, create `frontend-react/.env.local` with:

```env
VITE_API_URL=http://localhost:8000
```

## How to Run

You need **two terminals** running at the same time.

### Terminal 1 — FastAPI Backend

```powershell
cd E:\PROJECTS\ContractGaurd
.venv\Scripts\activate
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

### Terminal 2 — React Frontend

```powershell
cd E:\PROJECTS\ContractGaurd\frontend-react
npm install
npm run dev
```

Open `http://localhost:5173`. API docs at `http://localhost:8000/docs`.

## API Endpoints

### Auth (public)

| Method | Path | Description |
| ----- | ----- | ----- |
| POST | `/auth/register` | Create account → returns `access_token` + `user` |
| POST | `/auth/login` | Login → returns `access_token` + `user` |
| GET | `/auth/me` | Get current user *(requires token)* |

### Health (public)

| Method | Path | Description |
| ----- | ----- | ----- |
| GET | `/health` | Health check |

### Protected routes *(require `Authorization: Bearer <token>`)*

| Method | Path | Description |
| ----- | ----- | ----- |
| GET | `/chats` | List current user's chats |
| POST | `/chats` | Create chat for current user |
| GET | `/chats/{chat_id}` | Get one chat (owned by user) |
| PATCH | `/chats/{chat_id}` | Rename chat |
| DELETE | `/chats/{chat_id}` | Delete chat + messages |
| GET | `/chats/{chat_id}/messages` | Message history |
| POST | `/chats/{chat_id}/messages` | Send message (non-streaming) |
| POST | `/chats/{chat_id}/messages/stream` | Send message (SSE streaming) |
| GET | `/contracts` | List current user's contracts |
| POST | `/contracts/upload` | Upload a PDF for current user |
| GET | `/contracts/{contract_id}/download` | Download a contract PDF |
| DELETE | `/contracts/{contract_id}` | Delete contract (Neon + Pinecone namespace + local PDF) |
| GET | `/dashboard/summary` | Current user's dashboard payload |

## Configuration & Thresholds

| Setting | Value | Notes |
| ----- | ----- | ----- |
| `MAX_TOTAL_CHUNKS` | `6` | Total chunks returned across all contracts |
| `MIN_K_PER_CONTRACT` | `2` | Dynamic top-K lower bound |
| `MAX_K_PER_CONTRACT` | `5` | Dynamic top-K upper bound |
| `SIMILARITY_SCORE_THRESHOLD` | `0.78` | Pinecone cosine threshold (relevant \~0.82, irrelevant \~0.76) |
| Chunk size / overlap | `1200` / `250` | RecursiveCharacterTextSplitter |
| Embedding dimension | `768` | `gemini-embedding-001` with `output_dimensionality=768` |
| Pinecone index | `pactai-contracts` | 768-dim, cosine, AWS `us-east-1` |
| Pinecone namespace | `<user_id>_<file_hash>` | One namespace per user-contract pair |
| JWT expiry | `10080` min (7 days) | Configurable via `JWT_EXPIRE_MINUTES` |

## Testing Checklist

### Routing branches (after login)

| Prompt | Expected branch | Expected behavior |
| ----- | ----- | ----- |
| `Tell me a joke` | `none` | Fixed miscellaneous message, instant |
| `What is consideration in contract law?` | `general` | General legal explanation, no citations |
| `Who are the parties in pact 2.pdf?` | `contract` | Grounded answer citing pact 2.pdf page 1, streamed |
| `Compare payment terms in pact 2.pdf and pact 3.pdf.` | `contract` | Grounded comparison citing both files/pages, streamed |

### Auth & isolation checks

* `GET /chats` without token → `401`.
* Register User A → upload PDF → create chat.
* Register User B → B's Dashboard empty, B's `/chats` empty.
* B cannot `GET /chats/{A_chat}/messages`, `DELETE /contracts/{A_id}`, or download A's PDF → `404`.
* User A's Pinecone namespace starts with `<A_user_id>_`.
* Logout → back to Login screen; login again → data persists.

### Dashboard checks

* Upload duplicate PDF → "already exists" notice, counts unchanged.
* Upload new PDF → chunks indexed, contract appears at top of All Contracts.
* Click contract filename → token-authenticated blob download works.
* Hover filename → purple glow.
* Trash → confirm `✓` → contract deleted from Neon + user's Pinecone namespace + local PDF.
* Payment Tracking / Renewals & Expiry / Total Contracts reflect live user-scoped Neon data.

## Known Notes & Limitations

* **Token storage** — JWT is stored in `localStorage` (`pactai.token`) for simplicity. For production hardening, consider HttpOnly cookies.
* **Generic legal disclaimer** — Gemini appends a short disclaimer to legal/contract answers. Can be softened in `rag/prompts.py` (`SYSTEM_PROMPT` rule 10) if undesired.
* **Classifier boundary** — queries referring to a contract without `.pdf` (e.g., "car contract") may occasionally be classified as `general`; mentioning the filename or adding `.pdf` routes reliably to `contract`.
* **Pinecone namespace delete** — deleting a contract deletes the user-scoped namespace (`delete_all=True` on that namespace). Shared index remains intact for other users.
* **CORS** — currently allows `http://localhost:5173` and `http://127.0.0.1:5173`; update `CORS_ORIGINS` in `main.py` when deploying.