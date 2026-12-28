"""
main.py

FastAPI HTTP layer for PactAI.

Thin wrapper around the existing Python engine:
- backend.py  (LangGraph routed graph, get_response, generate_chat_title,
              extract_contract_details)
- database.py (SQLite: chats, messages, contracts, payments)
- uploads.py  (shared PDF upload pipeline)
- rag/*       (loader, embeddings, retriever, classifier, prompts)

Run with:
    uvicorn main:app --reload --port 8000
"""

from pathlib import Path
from datetime import date
from fastapi.responses import StreamingResponse, FileResponse
from fastapi import FastAPI, HTTPException, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

import database
from backend import get_response, generate_chat_title
from uploads import process_uploaded_pdf
import json

from langchain_core.messages import HumanMessage, AIMessage
from backend import llm, MISC_RESPONSE_TEXT
from rag.classifier import classify_query, select_relevant_contracts, determine_top_k
from rag.retriever import retrieve_from_contract_library, SIMILARITY_SCORE_THRESHOLD
from rag.prompts import build_prompt
from database import get_contract
from pathlib import Path

# ==========================================
# CONFIGURATION
# ==========================================

CORS_ORIGINS = [
    "http://localhost:5173",   # Vite dev server
    "http://127.0.0.1:5173",
]


# ==========================================
# APP + CORS
# ==========================================

app = FastAPI(title="PactAI API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Ensure tables exist on startup (database.py also calls init_db() at import).
database.init_db()


# ==========================================
# PYDANTIC MODELS
# ==========================================

class ChatCreate(BaseModel):
    title: str = "New Chat"


class ChatRename(BaseModel):
    title: str


class MessageCreate(BaseModel):
    message: str

def _normalize_response(response) -> str:
    """Collapse Gemini list-of-blocks content into a plain string."""
    if isinstance(response, str):
        return response
    if isinstance(response, list):
        text_parts = []
        for block in response:
            if isinstance(block, dict):
                if block.get("type") == "text":
                    text_parts.append(block.get("text", ""))
            elif isinstance(block, str):
                text_parts.append(block)
        return "\n".join(text_parts)
    return str(response)

# ==========================================
# HEALTH
# ==========================================

@app.get("/health")
def health():
    return {"status": "ok"}


# ==========================================
# CHATS
# ==========================================

@app.get("/chats")
def list_chats():
    return {"chats": database.get_all_chats()}


@app.post("/chats")
def create_chat(payload: ChatCreate):
    chat_id = database.create_chat(payload.title or "New Chat")
    chat = database.get_chat(chat_id)
    return {"chat": chat}


@app.get("/chats/{chat_id}")
def get_chat(chat_id: str):
    chat = database.get_chat(chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found.")
    return {"chat": chat}


@app.patch("/chats/{chat_id}")
def rename_chat(chat_id: str, payload: ChatRename):
    new_title = (payload.title or "").strip()
    if not new_title:
        raise HTTPException(status_code=400, detail="Title cannot be empty.")
    ok = database.rename_chat(chat_id, new_title)
    if not ok:
        raise HTTPException(status_code=404, detail="Chat not found.")
    return {"chat": database.get_chat(chat_id)}


@app.delete("/chats/{chat_id}")
def delete_chat(chat_id: str):
    ok = database.delete_chat(chat_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Chat not found.")
    return {"deleted": True}


# ==========================================
# MESSAGES
# ==========================================

@app.get("/chats/{chat_id}/messages")
def list_messages(chat_id: str):
    chat = database.get_chat(chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found.")
    return {"messages": database.get_chat_messages(chat_id)}


@app.post("/chats/{chat_id}/messages")
async def send_message(chat_id: str, payload: MessageCreate):
    """
    Save the user message, generate the assistant reply via the LangGraph
    routed graph, save the reply, and return both.

    Mirrors the Streamlit sequence exactly:
      save user msg → maybe generate title → load full history →
      get_response(history, chat_id) → save assistant msg.
    """
    chat = database.get_chat(chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found.")

    text = (payload.message or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Message cannot be empty.")

    database.save_message(chat_id, "user", text)

    # Generate title on the first message of a "New Chat" (same as Streamlit).
    chat_title = chat["title"]
    if chat_title == "New Chat":
        try:
            new_title = await run_in_threadpool(generate_chat_title, text)
            if new_title:
                database.rename_chat(chat_id, new_title)
                chat_title = new_title
        except Exception:
            # Title generation is best-effort; do not fail the message.
            pass

    history = database.get_chat_messages(chat_id)

    try:
        response_text = await run_in_threadpool(get_response, history, chat_id)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Response generation failed: {exc}",
        )

    response_text = _normalize_response(response_text)

    database.save_message(chat_id, "assistant", response_text)

    database.save_message(chat_id, "assistant", response_text)

    # Return the freshly saved messages so React can update without a refetch.
    messages = database.get_chat_messages(chat_id)

    # The last message is the assistant reply we just saved.
    assistant_message = messages[-1] if messages else None

    # Find the most recent user message before it. This does not rely on
    # adjacency (earlier tests may have left assistant messages back-to-back).
    user_message = None
    for m in reversed(messages[:-1]):
        if m.get("role") == "user":
            user_message = m
            break

    return {
        "user_message": user_message,
        "assistant_message": assistant_message,
        "chat_title": chat_title,
    }

@app.post("/chats/{chat_id}/messages/stream")
async def send_message_stream(chat_id: str, payload: MessageCreate):
    """
    Stream the assistant reply token-by-token via Server-Sent Events (SSE).

    Events emitted:
      event: token   data: {"text": "..."}
      event: done    data: {"user_message": {...}, "assistant_message": {...}, "chat_title": "..."}
      event: error   data: {"detail": "..."}
    """
    chat = database.get_chat(chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found.")

    text = (payload.message or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Message cannot be empty.")

    database.save_message(chat_id, "user", text)

    chat_title = chat["title"]
    if chat_title == "New Chat":
        try:
            new_title = await run_in_threadpool(generate_chat_title, text)
            if new_title:
                database.rename_chat(chat_id, new_title)
                chat_title = new_title
        except Exception:
            pass

    history = database.get_chat_messages(chat_id)

    # Build LangChain message list for normal_llm / classifier
    lc_messages = []
    for m in history:
        if m["role"] == "user":
            lc_messages.append(HumanMessage(content=m["content"]))
        elif m["role"] == "assistant":
            lc_messages.append(AIMessage(content=m["content"]))

    async def event_generator():
        full_text = ""
        try:
            # 1. Classify query
            classification = await run_in_threadpool(classify_query, text)
            qtype = classification.query_type

            if qtype == "none":
                full_text = MISC_RESPONSE_TEXT
                yield f"event: token\ndata: {json.dumps({'text': full_text})}\n\n"

            elif qtype == "general":
                # Stream normal LLM
                async for chunk in llm.astream(lc_messages):
                    piece = chunk.content
                    if isinstance(piece, list):
                        piece = "".join(
                            b.get("text", "")
                            for b in piece
                            if isinstance(b, dict) and b.get("type") == "text"
                        )
                    if piece:
                        full_text += piece
                        yield f"event: token\ndata: {json.dumps({'text': piece})}\n\n"

            else:
                # contract branch: run selector + top-K + retrieval synchronously in threadpool
                ready_contracts = database.get_all_contracts(status="ready")
                selection = await run_in_threadpool(
                    select_relevant_contracts, text, ready_contracts
                )
                selected_ids = selection.contract_ids

                if selected_ids:
                    contracts = []
                    for cid in selected_ids:
                        rec = get_contract(cid)
                        if rec and rec.get("status") == "ready":
                            contracts.append(rec)
                    if not contracts:
                        contracts = ready_contracts
                else:
                    contracts = ready_contracts

                valid = [
                    c for c in contracts
                    if c.get("vectorstore_path") and Path(c["vectorstore_path"]).is_dir()
                ]

                topk = await run_in_threadpool(
                    determine_top_k, text, len(valid)
                )
                k = topk.k_per_contract

                docs = await run_in_threadpool(
                    retrieve_from_contract_library,
                    text,
                    valid,
                    k,
                    6,
                    SIMILARITY_SCORE_THRESHOLD,
                )

                # build history (excluding latest user msg)
                prev_history = []
                for m in history[:-1]:
                    if m["role"] == "user":
                        prev_history.append({"role": "user", "content": m["content"]})
                    elif m["role"] == "assistant":
                        prev_history.append({"role": "assistant", "content": m["content"]})

                prompt = build_prompt(
                    question=text,
                    documents=docs,
                    history=prev_history,
                )

                async for chunk in llm.astream([HumanMessage(content=prompt)]):
                    piece = chunk.content
                    if isinstance(piece, list):
                        piece = "".join(
                            b.get("text", "")
                            for b in piece
                            if isinstance(b, dict) and b.get("type") == "text"
                        )
                    if piece:
                        full_text += piece
                        yield f"event: token\ndata: {json.dumps({'text': piece})}\n\n"

            # Normalize and save final assistant message
            from main import _normalize_response
            clean_text = _normalize_response(full_text)
            database.save_message(chat_id, "assistant", clean_text)

            messages = database.get_chat_messages(chat_id)
            assistant_message = messages[-1] if messages else None
            user_message = None
            for m in reversed(messages[:-1]):
                if m.get("role") == "user":
                    user_message = m
                    break

            done_payload = {
                "user_message": user_message,
                "assistant_message": assistant_message,
                "chat_title": chat_title,
            }
            yield f"event: done\ndata: {json.dumps(done_payload)}\n\n"

        except Exception as exc:
            yield f"event: error\ndata: {json.dumps({'detail': str(exc)})}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
# ==========================================
# CONTRACTS + UPLOAD
# ==========================================

@app.get("/contracts")
def list_contracts():
    """
    List contracts for the dashboard, excluding the known legacy
    migration placeholder (failed records with no SHA-256 hash).
    """
    contracts = database.get_all_contracts()
    visible = [
        c for c in contracts
        if not (c.get("status") == "failed" and not c.get("file_hash"))
    ]
    return {"contracts": visible}

@app.get("/contracts/{contract_id}/download")
def download_contract(contract_id: str):
    """Download the original PDF file for a contract."""
    contract = database.get_contract(contract_id)
    if not contract:
        raise HTTPException(status_code=404, detail="Contract not found.")

    file_path = contract.get("file_path")
    if not file_path or not Path(file_path).is_file():
        raise HTTPException(status_code=404, detail="PDF file not found on disk.")

    filename = contract.get("filename") or Path(file_path).name
    return FileResponse(
        path=file_path,
        media_type="application/pdf",
        filename=filename,
    )

@app.post("/contracts/upload")
async def upload_contract(
    file: UploadFile = File(...),
    chat_id: str | None = Form(default=None),
):
    """
    Upload a PDF into the central contract library.

    Wraps uploads.process_uploaded_pdf. Accepts an optional chat_id for the
    legacy chat_documents association; React will normally omit it.
    """
    if not file.filename:
        raise HTTPException(status_code=400, detail="No filename provided.")

    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="The uploaded PDF is empty.")

    try:
        result = await run_in_threadpool(
            process_uploaded_pdf,
            file.filename,
            data,
            chat_id,
        )
    except ValueError as exc:
        # Bad input: empty, non-PDF, no extractable text.
        raise HTTPException(status_code=400, detail=str(exc))
    except FileNotFoundError as exc:
        # Existing record but PDF/index missing on disk.
        raise HTTPException(status_code=409, detail=str(exc))
    except RuntimeError as exc:
        # Duplicate-but-not-ready, or retrieval runtime errors.
        raise HTTPException(status_code=409, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Upload failed: {exc}")

    return result


@app.delete("/contracts/{contract_id}")
def delete_contract(contract_id: str):
    """Delete a contract from the database and remove its stored PDF/index."""
    contract = database.get_contract(contract_id)
    if not contract:
        raise HTTPException(status_code=404, detail="Contract not found.")

    ok = database.delete_contract(contract_id)
    if not ok:
        raise HTTPException(status_code=500, detail="Failed to delete contract.")

    return {"deleted": True, "contract_id": contract_id}
# ==========================================
# DASHBOARD SUMMARY
# ==========================================

@app.get("/dashboard/summary")
def dashboard_summary():
    """
    Bundled dashboard payload so the React dashboard needs a single request.

    Reuses the same logic as the Streamlit dashboard: contracts list,
    payments with contract filenames, four counts, and the renewals/expiry
    rows.
    """
    # Contracts (excluding the legacy placeholder)
    all_contracts = database.get_all_contracts()
    contracts = [
        c for c in all_contracts
        if not (c.get("status") == "failed" and not c.get("file_hash"))
    ]

    # Payments with contract filename (same query as frontend.get_dashboard_payments)
    with database.get_connection() as conn:
        rows = conn.execute("""
            SELECT
                p.id,
                p.contract_id,
                c.filename,
                p.description,
                p.amount,
                p.currency,
                p.due_date,
                p.status,
                p.paid_at
            FROM contract_payments AS p
            JOIN contracts AS c ON c.id = p.contract_id
            ORDER BY
                CASE WHEN p.due_date IS NULL THEN 1 ELSE 0 END,
                date(p.due_date) ASC
        """).fetchall()
    payments = [dict(row) for row in rows]

    # Counts
    new_contracts = database.get_new_contract_count(days=30)
    upcoming_renewals = database.get_upcoming_renewal_count(days=30)
    payment_due_contracts = database.get_payment_due_contract_count()

    # "Contract due in 30 days" loop (same as Streamlit dashboard)
    today = date.today()
    contract_due_count = 0
    for contract in contracts:
        end_date = contract.get("contract_end_date")
        if end_date:
            try:
                days_left = (date.fromisoformat(str(end_date)[:10]) - today).days
                if 0 <= days_left <= 30:
                    contract_due_count += 1
            except ValueError:
                pass

    # Renewal/expiry rows (same filter as Streamlit)
    date_rows = [
        {
            "contract": c.get("filename") or "Untitled",
            "renewal": c.get("renewal_date") or None,
            "expiry": c.get("contract_end_date") or None,
        }
        for c in contracts
        if c.get("renewal_date") or c.get("contract_end_date")
    ]

    return {
        "counts": {
            "new_contracts": new_contracts,
            "upcoming_renewals": upcoming_renewals,
            "contract_due": contract_due_count,
            "payment_due": payment_due_contracts,
        },
        "contracts": contracts,
        "payments": payments,
        "date_rows": date_rows,
    }