"""
main.py

FastAPI HTTP layer for PactAI — multi-user auth (JWT).

Thin wrapper around the existing Python engine:
- backend.py  (LangGraph routed graph, get_response, generate_chat_title,
              extract_contract_details)
- database.py (Neon Postgres: users, chats, messages, contracts, payments)
- uploads.py  (shared PDF upload pipeline, user-scoped)
- auth.py     (password hashing, JWT, get_current_user)
- rag/*       (loader, embeddings, retriever, classifier, prompts)

Run with:
    uvicorn main:app --reload --port 8000
"""

import json
from pathlib import Path
from datetime import date

from fastapi import FastAPI, HTTPException, UploadFile, File, Form, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse, FileResponse
from pydantic import BaseModel

import database
import auth
from auth import get_current_user
from backend import get_response, generate_chat_title, llm, MISC_RESPONSE_TEXT
from uploads import process_uploaded_pdf
from rag.classifier import classify_query, select_relevant_contracts, determine_top_k
from rag.retriever import retrieve_from_contract_library, SIMILARITY_SCORE_THRESHOLD
from rag.prompts import build_prompt
from langchain_core.messages import HumanMessage, AIMessage
from supabase_storage import download_pdf

# ==========================================
# CONFIGURATION
# ==========================================

CORS_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "https://pact-ai-chi.vercel.app/",   # ← your actual Vercel URL
]


# ==========================================
# APP + CORS
# ==========================================

app = FastAPI(title="PactAI API", version="2.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

database.init_db()


# ==========================================
# PYDANTIC MODELS
# ==========================================

class RegisterRequest(BaseModel):
    email: str
    password: str
    name: str | None = None


class LoginRequest(BaseModel):
    email: str
    password: str


class ChatCreate(BaseModel):
    title: str = "New Chat"


class ChatRename(BaseModel):
    title: str


class MessageCreate(BaseModel):
    message: str


# ==========================================
# HELPERS
# ==========================================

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


def _user_public(user: dict) -> dict:
    return {
        "id": user["id"],
        "email": user["email"],
        "name": user.get("name") or user["email"].split("@")[0],
    }


# ==========================================
# HEALTH
# ==========================================

@app.get("/health")
def health():
    return {"status": "ok"}


# ==========================================
# AUTH
# ==========================================

@app.post("/auth/register")
def register(payload: RegisterRequest):
    email = (payload.email or "").strip().lower()
    password = payload.password or ""
    if not email or "@" not in email:
        raise HTTPException(status_code=400, detail="Valid email is required.")
    if len(password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters.")

    if database.get_user_by_email(email):
        raise HTTPException(status_code=409, detail="Email already registered.")

    try:
        password_hash = auth.hash_password(password)
        user_id = database.create_user(email, password_hash, payload.name)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Registration failed: {exc}")

    user = database.get_user(user_id)
    token = auth.create_access_token(user_id)
    return {"access_token": token, "token_type": "bearer", "user": _user_public(user)}


@app.post("/auth/login")
def login(payload: LoginRequest):
    email = (payload.email or "").strip().lower()
    password = payload.password or ""

    user = database.get_user_by_email(email)
    if not user or not auth.verify_password(password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    token = auth.create_access_token(user["id"])
    return {"access_token": token, "token_type": "bearer", "user": _user_public(user)}


@app.get("/auth/me")
def me(user: dict = Depends(get_current_user)):
    return {"user": _user_public(user)}


# ==========================================
# CHATS (user-scoped)
# ==========================================

@app.get("/chats")
def list_chats(user: dict = Depends(get_current_user)):
    return {"chats": database.get_all_chats(user["id"])}


@app.post("/chats")
def create_chat(payload: ChatCreate, user: dict = Depends(get_current_user)):
    chat_id = database.create_chat(user["id"], payload.title or "New Chat")
    chat = database.get_chat(chat_id, user["id"])
    return {"chat": chat}


@app.get("/chats/{chat_id}")
def get_chat(chat_id: str, user: dict = Depends(get_current_user)):
    chat = database.get_chat(chat_id, user["id"])
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found.")
    return {"chat": chat}


@app.patch("/chats/{chat_id}")
def rename_chat(chat_id: str, payload: ChatRename, user: dict = Depends(get_current_user)):
    new_title = (payload.title or "").strip()
    if not new_title:
        raise HTTPException(status_code=400, detail="Title cannot be empty.")
    ok = database.rename_chat(chat_id, user["id"], new_title)
    if not ok:
        raise HTTPException(status_code=404, detail="Chat not found.")
    return {"chat": database.get_chat(chat_id, user["id"])}


@app.delete("/chats/{chat_id}")
def delete_chat(chat_id: str, user: dict = Depends(get_current_user)):
    ok = database.delete_chat(chat_id, user["id"])
    if not ok:
        raise HTTPException(status_code=404, detail="Chat not found.")
    return {"deleted": True}


# ==========================================
# MESSAGES (user-scoped)
# ==========================================

@app.get("/chats/{chat_id}/messages")
def list_messages(chat_id: str, user: dict = Depends(get_current_user)):
    chat = database.get_chat(chat_id, user["id"])
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found.")
    try:
        msgs = database.get_chat_messages(chat_id, user["id"])
    except PermissionError:
        raise HTTPException(status_code=404, detail="Chat not found.")
    return {"messages": msgs}


@app.post("/chats/{chat_id}/messages")
async def send_message(chat_id: str, payload: MessageCreate, user: dict = Depends(get_current_user)):
    user_id = user["id"]
    chat = database.get_chat(chat_id, user_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found.")

    text = (payload.message or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Message cannot be empty.")

    database.save_message(chat_id, user_id, "user", text)

    chat_title = chat["title"]
    if chat_title == "New Chat":
        try:
            new_title = await run_in_threadpool(generate_chat_title, text)
            if new_title:
                database.rename_chat(chat_id, user_id, new_title)
                chat_title = new_title
        except Exception:
            pass

    history = database.get_chat_messages(chat_id, user_id)

    try:
        response_text = await run_in_threadpool(get_response, history, chat_id, user_id)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Response generation failed: {exc}",
        )

    response_text = _normalize_response(response_text)
    database.save_message(chat_id, user_id, "assistant", response_text)

    messages = database.get_chat_messages(chat_id, user_id)
    assistant_message = messages[-1] if messages else None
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
async def send_message_stream(chat_id: str, payload: MessageCreate, user: dict = Depends(get_current_user)):
    """
    Stream the assistant reply token-by-token via Server-Sent Events (SSE).

    Events: token, done, error.
    """
    user_id = user["id"]
    chat = database.get_chat(chat_id, user_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found.")

    text = (payload.message or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Message cannot be empty.")

    database.save_message(chat_id, user_id, "user", text)

    chat_title = chat["title"]
    if chat_title == "New Chat":
        try:
            new_title = await run_in_threadpool(generate_chat_title, text)
            if new_title:
                database.rename_chat(chat_id, user_id, new_title)
                chat_title = new_title
        except Exception:
            pass

    history = database.get_chat_messages(chat_id, user_id)

    lc_messages = []
    for m in history:
        if m["role"] == "user":
            lc_messages.append(HumanMessage(content=m["content"]))
        elif m["role"] == "assistant":
            lc_messages.append(AIMessage(content=m["content"]))

    async def event_generator():
        full_text = ""
        try:
            classification = await run_in_threadpool(classify_query, text)
            qtype = classification.query_type

            if qtype == "none":
                full_text = MISC_RESPONSE_TEXT
                yield f"event: token\ndata: {json.dumps({'text': full_text})}\n\n"

            elif qtype == "general":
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
                ready_contracts = database.get_all_contracts(user_id, status="ready")
                selection = await run_in_threadpool(
                    select_relevant_contracts, text, ready_contracts
                )
                selected_ids = selection.contract_ids

                if selected_ids:
                    contracts = []
                    for cid in selected_ids:
                        rec = database.get_contract(cid, user_id)
                        if rec and rec.get("status") == "ready":
                            contracts.append(rec)
                    if not contracts:
                        contracts = ready_contracts
                else:
                    contracts = ready_contracts

                valid = [
                    c for c in contracts
                    if c.get("vectorstore_path") or c.get("file_hash")
                ]

                topk = await run_in_threadpool(determine_top_k, text, len(valid))
                k = topk.k_per_contract

                docs = await run_in_threadpool(
                    retrieve_from_contract_library,
                    text,
                    valid,
                    k,
                    6,
                    SIMILARITY_SCORE_THRESHOLD,
                )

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

            clean_text = _normalize_response(full_text)
            database.save_message(chat_id, user_id, "assistant", clean_text)

            messages = database.get_chat_messages(chat_id, user_id)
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
# CONTRACTS (user-scoped)
# ==========================================

@app.get("/contracts")
def list_contracts(user: dict = Depends(get_current_user)):
    contracts = database.get_all_contracts(user["id"])
    visible = [
        c for c in contracts
        if not (c.get("status") == "failed" and not c.get("file_hash"))
    ]
    return {"contracts": visible}


@app.get("/contracts/{contract_id}/download")
def download_contract(contract_id: str, user: dict = Depends(get_current_user)):
    contract = database.get_contract(contract_id, user["id"])
    if not contract:
        raise HTTPException(status_code=404, detail="Contract not found.")

    storage_key = contract.get("file_path")
    if not storage_key:
        raise HTTPException(status_code=404, detail="PDF key not found.")

    try:
        pdf_bytes = download_pdf(storage_key)
    except Exception as exc:
        raise HTTPException(status_code=404, detail=f"PDF not found in storage: {exc}")

    from fastapi.responses import Response
    filename = contract.get("filename") or "contract.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/contracts/upload")
async def upload_contract(
    file: UploadFile = File(...),
    chat_id: str | None = Form(default=None),
    user: dict = Depends(get_current_user),
):
    if not file.filename:
        raise HTTPException(status_code=400, detail="No filename provided.")

    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="The uploaded PDF is empty.")

    try:
        result = await run_in_threadpool(
            process_uploaded_pdf,
            user["id"],
            file.filename,
            data,
            chat_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Upload failed: {exc}")

    return result


@app.delete("/contracts/{contract_id}")
def delete_contract(contract_id: str, user: dict = Depends(get_current_user)):
    contract = database.get_contract(contract_id, user["id"])
    if not contract:
        raise HTTPException(status_code=404, detail="Contract not found.")

    ok = database.delete_contract(contract_id, user["id"])
    if not ok:
        raise HTTPException(status_code=500, detail="Failed to delete contract.")

    return {"deleted": True, "contract_id": contract_id}


# ==========================================
# DASHBOARD SUMMARY (user-scoped)
# ==========================================

@app.get("/dashboard/summary")
def dashboard_summary(user: dict = Depends(get_current_user)):
    user_id = user["id"]

    all_contracts = database.get_all_contracts(user_id)
    contracts = [
        c for c in all_contracts
        if not (c.get("status") == "failed" and not c.get("file_hash"))
    ]

    payments = database.get_dashboard_payments(user_id)

    new_contracts = database.get_new_contract_count(user_id, days=30)
    upcoming_renewals = database.get_upcoming_renewal_count(user_id, days=30)
    payment_due_contracts = database.get_payment_due_contract_count(user_id)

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