# PactAI --- AI Contract Analysis & Chat

PactAI is an AI-powered contract analysis assistant. Upload PDF
contracts, ask questions about their clauses, parties, payment terms,
dates, or obligations, and get evidence-grounded answers with contract
filenames and page references. You can also compare multiple contracts
and track renewals, expiries, and payment milestones from a central
workspace.

---

## Features

- **Central Contract Library** --- upload PDFs once; every chat can
  search across all uploaded contracts.
- **Evidence-grounded RAG** --- answers are generated only from
  retrieved contract chunks, citing filename and page.
- **Three-branch intelligent routing** --- automatically routes
  messages into chit-chat (`none`), general legal/contract knowledge
  (`general`), or contract-specific retrieval (`contract`).
- **Dynamic Top-K Retrieval** --- an LLM decides how many chunks to
  fetch per contract (2--5) based on the question.
- **Token-by-token streaming** --- assistant answers stream in real
  time via Server-Sent Events (SSE).
- **Contract Dashboard** --- view total contracts, renewals & expiry
  dates, payment milestones, and upload/download/delete contracts.
- **Chat Management** --- create, rename, delete chats; persistent
  conversation history.
- **PDF upload from Dashboard or Chat** --- attach a PDF directly in
  chat or via the dashboard.
- **Dark glassmorphic UI** --- modern Vite + React frontend with a
  purple/pink aesthetic.

---

## Tech Stack

---

Layer Technology

---

**Frontend** Vite + React (JavaScript),
ReactMarkdown

**Backend API** FastAPI + Uvicorn

**Orchestration** LangGraph (routed state graph)

**Chat LLM** Google Gemini
`gemini-3.1-flash-lite`

**Title / Classifier LLM** Groq `openai/gpt-oss-120b`

**Contract Selector / Top-K LLM** Gemini `gemini-3.1-flash-lite`

**Embeddings** Google
`models/gemini-embedding-001` (768
dimensions)

**Vector Store** Pinecone Starter (index
`pactai-contracts`, 768-dim,
cosine)

**Relational Database** Neon Postgres (`DATABASE_URL`)

**PDF Loading** PyPDFLoader +
RecursiveCharacterTextSplitter
(chunk 1200, overlap 250)

---

---

# 1. PactAI — High-Level System Architecture

```mermaid
flowchart TD
    A["React Frontend<br/>Vite + React<br/><br/>Dashboard • Chat • Settings<br/>Contracts • Payments • Renewals<br/>Upload • Search • Download • Delete<br/>Chat history • Streaming • PDF attach"]

    B["FastAPI Backend<br/>main.py<br/><br/>REST API • JSON • SSE<br/>PDF multipart uploads<br/>Chat • Contract • Dashboard endpoints"]

    C["PDF Ingestion<br/>uploads.py<br/><br/>SHA-256 • PDF processing<br/>Gemini embeddings • Pinecone indexing"]

    D["Chat & RAG Orchestration<br/>backend.py + LangGraph<br/><br/>Query routing • Contract selection<br/>Retrieval • Answer generation"]

    E["Local PDF Storage<br/>contract_library/contracts/{hash}/"]

    F[("Pinecone<br/>Index: pactai-contracts<br/>One namespace per contract<br/>768 dimensions • Cosine")]

    G[("Neon PostgreSQL<br/>Chats • Messages<br/>Contracts • Payments")]

    A <-->|"HTTP / JSON / SSE"| B
    B -->|"PDF upload"| C
    B -->|"Chat requests"| D

    C -->|"Save uploaded PDF"| E
    C -->|"Store contract vectors"| F
    C -->|"Save contract and payment data"| G

    D <-->|"Read/write chat and contract data"| G
    D -->|"Retrieve contract chunks"| F
```

## Main Components

| Component                    | Responsibility                                               |
| ---------------------------- | ------------------------------------------------------------ |
| **React Frontend**           | Dashboard, contract management and chat interface            |
| **FastAPI (`main.py`)**      | API endpoints and communication between frontend and backend |
| **`uploads.py`**             | PDF ingestion, duplicate detection, embedding and indexing   |
| **`backend.py` + LangGraph** | Query routing, RAG workflow and response generation          |
| **Local Storage**            | Stores uploaded contract PDFs                                |
| **Pinecone**                 | Stores and retrieves contract embeddings                     |
| **Neon PostgreSQL**          | Stores chats, messages, contracts and payment records        |

## Main API Groups

- **Health:** `/health`
- **Chats:** `/chats`, `/chats/{id}/messages`, `/chats/{id}/messages/stream`
- **Contracts:** `/contracts`, `/contracts/upload`, `/contracts/{id}/download`, `/contracts/{id}`
- **Dashboard:** `/dashboard/summary`

## 2. PDF Ingestion Pipeline

```mermaid
flowchart TD
    A[User uploads PDF] --> B[FastAPI: POST /contracts/upload]
    B --> C[process_uploaded_pdf]
    C --> D[Calculate SHA-256 hash]
    D --> E{Contract already exists?}

    E -- Yes --> F[Verify status and reuse namespace]
    E -- No --> G[Save PDF locally]
    G --> H[Create Neon contract record]
    H --> I[Load and split PDF<br/>Chunk: 1200 | Overlap: 250]
    I --> J[Generate Gemini embeddings<br/>768 dimensions]
    J --> K[Upsert vectors to Pinecone<br/>Namespace: file_hash]
    K --> L[Extract dates, renewals and payments]
    L --> M[Save payment details to Neon]
    M --> N[Set contract status: ready]

    F --> O[Return upload result]
    N --> O
```

**Output:** `document_id`, `filename`, `chunks_count`, `duplicate`, `extraction_error`.

---

## 3. LangGraph Routing & RAG — Non-Streaming

```mermaid
flowchart TD
    A[User message] --> B[FastAPI: save message and load history]
    B --> C[backend.get_response]
    C --> D[Classify query<br/>Groq + structured output]

    D -->|general| E[Normal LLM response<br/>Gemini]
    D -->|none| F[Fixed miscellaneous response]
    D -->|contract| G[Identify relevant contracts<br/>Gemini]

    G --> H[Resolve Pinecone namespaces]
    H --> I[Determine dynamic Top-K<br/>Gemini: 2–5]
    I --> J[Retrieve and filter chunks<br/>Threshold: 0.78 | Max: 6]
    J --> K[Build RAG prompt<br/>Question + context + history]
    K --> L[Generate grounded answer<br/>Gemini]

    E --> M[Normalize response]
    F --> M
    L --> M
    M --> N[Save assistant response to Neon]
    N --> O[Return chat response]
```

---

## 4. Streaming Path — Server-Sent Events (SSE)

```mermaid
flowchart TD
    A[React Chat sends message] --> B[FastAPI streaming endpoint]
    B --> C[Save message and load history]
    C --> D[Classify query<br/>Groq]

    D -->|none| E[Emit fixed response]
    D -->|general| F[Stream Gemini response]
    D -->|contract| G[Select contracts and namespaces]
    G --> H[Determine dynamic Top-K]
    H --> I[Retrieve relevant chunks<br/>Pinecone]
    I --> J[Build RAG prompt]
    J --> K[Stream Gemini answer]

    E --> L[Emit SSE token events]
    F --> L
    K --> L
    L --> M[React updates assistant message]
    M --> N[Normalize and save response to Neon]
    N --> O[Emit SSE done event]
```

---

## 5. Retrieval & Ranking

```mermaid
flowchart TD
    A[Query + selected contracts] --> B[Search each Pinecone namespace]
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

| Setting                    |                Value |
| -------------------------- | -------------------: |
| Dynamic Top-K per contract |                  2–5 |
| Relevance threshold        |                 0.78 |
| Maximum final chunks       |                    6 |
| Vector database            |             Pinecone |
| Namespace                  | Contract `file_hash` |

---

## Project Structure

```text
PactAI/
├── main.py                  # FastAPI app, endpoints, SSE streaming
├── backend.py               # LangGraph graph, LLMs, title & metadata extraction
├── database.py              # Neon Postgres data access (chats, messages, contracts, payments)
├── uploads.py               # Shared PDF ingestion pipeline
├── requirements.txt         # Python dependencies
├── .env.example              # Environment variable template
├── memory.md                # Internal project memory & architecture notes
├── rag/
│   ├── loader.py             # PyPDFLoader + RecursiveCharacterTextSplitter
│   ├── embeddings.py         # Gemini embeddings + Pinecone upsert/load
│   ├── retriever.py          # Cross-contract retrieval + threshold
│   ├── classifier.py         # Query classification, contract selection, dynamic top-K
│   └── prompts.py            # SYSTEM_PROMPT, build_prompt, formatting
├── contract_library/
│   └── contracts/<hash>/     # Local uploaded PDFs
└── frontend-react/
    ├── .env.local            # VITE_API_URL=http://localhost:8000
    ├── index.html            # Title PactAI + custom favicon
    └── src/
        ├── api/client.js     # apiGet, apiPost, apiPatch, apiDelete, apiUpload, apiStream
        ├── pages/
        │   ├── Dashboard.jsx  # Cards, tables, upload/download/delete, quick-ask, AI orb
        │   └── Chat.jsx       # Conversations, streaming messages, markdown, PDF attach
        ├── App.jsx            # Top navbar, routing, health check
        └── App.css            # Dark glassmorphic theme
```

---

## Environment Variables

Create `.env` in the project root with:

```env
GOOGLE_API_KEY=your_google_api_key_here
GROQ_API_KEY=your_groq_api_key_here
DATABASE_URL=postgresql://user:password@host-pooler.region.aws.neon.tech/dbname?sslmode=require
PINECONE_API_KEY=your_pinecone_api_key_here
```

For the frontend, create `frontend-react/.env.local` with:

```env
VITE_API_URL=http://localhost:8000
```

---

## How to Run

You need **two terminals** running at the same time.

### Terminal 1 --- FastAPI Backend

```powershell
cd E:\PROJECTS\ContractGaurd
.venv\Scripts\activate
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

### Terminal 2 --- React Frontend

```powershell
cd E:\PROJECTS\ContractGaurd\frontend-react
npm install
npm run dev
```

Open `http://localhost:5173` in your browser. API docs are at
`http://localhost:8000/docs`.

---

## API Endpoints

---

Method Path Description

---

GET `/health` Health check

GET `/chats` List all chats

POST `/chats` Create a new chat

GET `/chats/{chat_id}` Get a single chat

PATCH `/chats/{chat_id}` Rename a chat

DELETE `/chats/{chat_id}` Delete a chat and its
messages

GET `/chats/{chat_id}/messages` Get chat message
history

POST `/chats/{chat_id}/messages` Send message
(non-streaming)

POST `/chats/{chat_id}/messages/stream` Send message (SSE
streaming)

GET `/contracts` List contracts
(excludes legacy
placeholders)

POST `/contracts/upload` Upload a PDF contract

GET `/contracts/{contract_id}/download` Download a contract PDF

DELETE `/contracts/{contract_id}` Delete a contract
(Neon + Pinecone +
local PDF)

GET `/dashboard/summary` Bundled dashboard
payload (counts,
contracts, payments,
dates)

---

---

## Configuration & Thresholds

---

Setting Value Notes

---

`MAX_TOTAL_CHUNKS` `6` Total chunks returned across all
contracts

`MIN_K_PER_CONTRACT` `2` Dynamic top-K lower bound

`MAX_K_PER_CONTRACT` `5` Dynamic top-K upper bound

`SIMILARITY_SCORE_THRESHOLD` `0.78` Pinecone cosine threshold
(relevant \~0.82, irrelevant
\~0.76)

Chunk size / overlap `1200` / `250` RecursiveCharacterTextSplitter

Embedding dimension `768` `gemini-embedding-001` with
`output_dimensionality=768`

Pinecone index `pactai-contracts` 768-dim, cosine, AWS us-east-1

Pinecone namespace contract `file_hash` One namespace per contract

---

---

## Testing Checklist

Use these prompts to verify the three routing branches:

---

Prompt Expected Branch Expected Behavior

---

`Tell me a joke` `none` Fixed miscellaneous
message, instant

`What is consideration in contract law?` `general` General legal
explanation, no
citations

`Who are the parties in pact 2.pdf?` `contract` Grounded answer citing
pact 2.pdf page 1,
streamed

`Compare payment terms in pact 2.pdf and pact 3.pdf.` `contract` Grounded comparison
citing both
files/pages, streamed

---

Dashboard checks:

- Upload a duplicate PDF → "already exists" notice, counts unchanged.
- Upload a new PDF → chunks indexed, contract appears at top of All
  Contracts.
- Click a contract filename → downloads the PDF.
- Hover a contract filename → purple glow.
- Click trash → confirm `✓` → contract deleted from Neon + Pinecone
  namespace + local PDF.
- Payment Tracking / Renewals & Expiry / Total Contracts reflect live
  Neon data.

---

## Known Notes & Limitations

- **Single-user mode** --- no authentication; active chat ID is
  persisted in `localStorage`.
- **Generic legal disclaimer** --- Gemini appends a short disclaimer
  to legal/contract answers. Can be softened in `rag/prompts.py`
  (`SYSTEM_PROMPT` rule 10) if undesired.
- **Classifier boundary** --- queries that refer to a contract without
  `.pdf` (e.g., "car contract") may occasionally be classified as
  `general`; mentioning the filename or adding a `.pdf` routes
  reliably to `contract`.

---

## License

Internal / personal project --- see repository owner for usage terms.
