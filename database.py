import hashlib
import os
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from dotenv import load_dotenv

load_dotenv()

# ==========================================
# DATABASE CONFIGURATION (Neon Postgres)
# ==========================================

DATABASE_URL = os.environ["DATABASE_URL"]


def get_connection():
    return psycopg.connect(DATABASE_URL, row_factory=dict_row)


def get_timestamp():
    return datetime.now(timezone.utc).isoformat()


def calculate_file_hash(file_path):
    sha256 = hashlib.sha256()
    with open(file_path, "rb") as file:
        for block in iter(lambda: file.read(1024 * 1024), b""):
            sha256.update(block)
    return sha256.hexdigest()


# ==========================================
# INITIALIZE DATABASE (fresh multi-user schema)
# ==========================================

def init_db():
    """Create tables if they don't exist (idempotent, preserves data)."""
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                email TEXT UNIQUE NOT NULL,
                name TEXT,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS chats (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                title TEXT NOT NULL DEFAULT 'New Chat',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_chats_user_id ON chats(user_id)")

        cur.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id SERIAL PRIMARY KEY,
                chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_messages_chat_id ON messages(chat_id)")

        cur.execute("""
            CREATE TABLE IF NOT EXISTS contracts (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                filename TEXT NOT NULL,
                file_path TEXT NOT NULL,
                vectorstore_path TEXT NOT NULL,
                file_hash TEXT,
                uploaded_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'processing'
                    CHECK (status IN ('processing', 'ready', 'failed')),
                renewal_date TEXT,
                contract_end_date TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (user_id, file_hash)
            )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_contracts_user_id ON contracts(user_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_contracts_uploaded_at ON contracts(uploaded_at)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_contracts_status ON contracts(status)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_contracts_renewal_date ON contracts(renewal_date)")

        cur.execute("""
            CREATE TABLE IF NOT EXISTS contract_payments (
                id TEXT PRIMARY KEY,
                contract_id TEXT NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
                description TEXT,
                amount DOUBLE PRECISION NOT NULL CHECK (amount >= 0),
                currency TEXT NOT NULL DEFAULT 'INR',
                due_date TEXT,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'paid')),
                paid_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_contract_payments_contract_id ON contract_payments(contract_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_contract_payments_due_date ON contract_payments(due_date, status)")

        conn.commit()


# ==========================================
# USER OPERATIONS
# ==========================================

def create_user(email: str, password_hash: str, name: str | None = None):
    email = email.strip().lower()
    user_id = str(uuid.uuid4())
    ts = get_timestamp()
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO users (id, email, name, password_hash, created_at) VALUES (%s, %s, %s, %s, %s)",
            (user_id, email, name or email.split("@")[0], password_hash, ts),
        )
        conn.commit()
    return user_id


def get_user_by_email(email: str):
    email = email.strip().lower()
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM users WHERE email = %s", (email,))
        return cur.fetchone()


def get_user(user_id: str):
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM users WHERE id = %s", (user_id,))
        return cur.fetchone()


# ==========================================
# CHAT OPERATIONS (user-scoped)
# ==========================================

def create_chat(user_id: str, title="New Chat"):
    chat_id = str(uuid.uuid4())
    ts = get_timestamp()
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO chats (id, user_id, title, created_at, updated_at) VALUES (%s, %s, %s, %s, %s)",
            (chat_id, user_id, title, ts, ts),
        )
        conn.commit()
    return chat_id


def get_all_chats(user_id: str):
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT * FROM chats WHERE user_id = %s ORDER BY updated_at DESC",
            (user_id,),
        )
        return cur.fetchall()


def get_chat(chat_id: str, user_id: str):
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT * FROM chats WHERE id = %s AND user_id = %s",
            (chat_id, user_id),
        )
        return cur.fetchone()


def rename_chat(chat_id: str, user_id: str, new_title: str):
    new_title = new_title.strip()
    if not new_title:
        return False
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE chats SET title = %s, updated_at = %s WHERE id = %s AND user_id = %s",
            (new_title, get_timestamp(), chat_id, user_id),
        )
        conn.commit()
        return cur.rowcount > 0


def delete_chat(chat_id: str, user_id: str):
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "DELETE FROM chats WHERE id = %s AND user_id = %s",
            (chat_id, user_id),
        )
        conn.commit()
        return cur.rowcount > 0


# ==========================================
# MESSAGE OPERATIONS (user-scoped via chat)
# ==========================================

def save_message(chat_id: str, user_id: str, role: str, content: str):
    if role not in ("user", "assistant"):
        raise ValueError("Role must be 'user' or 'assistant'.")
    ts = get_timestamp()
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM chats WHERE id = %s AND user_id = %s",
            (chat_id, user_id),
        )
        if not cur.fetchone():
            raise ValueError(f"Chat {chat_id} does not exist for this user.")
        cur.execute(
            "INSERT INTO messages (chat_id, role, content, created_at) VALUES (%s, %s, %s, %s)",
            (chat_id, role, content, ts),
        )
        cur.execute(
            "UPDATE chats SET updated_at = %s WHERE id = %s",
            (ts, chat_id),
        )
        conn.commit()


def get_chat_messages(chat_id: str, user_id: str):
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM chats WHERE id = %s AND user_id = %s",
            (chat_id, user_id),
        )
        if not cur.fetchone():
            raise PermissionError("Chat not found or not owned by user.")
        cur.execute(
            "SELECT id, chat_id, role, content, created_at FROM messages WHERE chat_id = %s ORDER BY id ASC",
            (chat_id,),
        )
        return cur.fetchall()


# ==========================================
# CONTRACT OPERATIONS (user-scoped)
# ==========================================

def get_contract_by_hash(file_hash: str, user_id: str):
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT * FROM contracts WHERE file_hash = %s AND user_id = %s",
            (file_hash, user_id),
        )
        return cur.fetchone()


def save_contract(
    user_id: str,
    filename: str,
    file_path: str,
    vectorstore_path: str,
    file_hash: str,
    status="processing",
    renewal_date=None,
    contract_end_date=None,
):
    if not file_hash:
        raise ValueError("file_hash is required for library uploads.")
    if status not in ("processing", "ready", "failed"):
        raise ValueError("Invalid contract status.")

    existing = get_contract_by_hash(file_hash, user_id)
    if existing:
        return existing["id"], False

    contract_id = str(uuid.uuid4())
    ts = get_timestamp()
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO contracts (
                id, user_id, filename, file_path, vectorstore_path, file_hash,
                uploaded_at, status, renewal_date, contract_end_date,
                created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (
            contract_id, user_id, filename, str(file_path), str(vectorstore_path),
            file_hash, ts, status, renewal_date, contract_end_date, ts, ts,
        ))
        conn.commit()
    return contract_id, True


def get_contract(contract_id: str, user_id: str):
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT * FROM contracts WHERE id = %s AND user_id = %s",
            (contract_id, user_id),
        )
        return cur.fetchone()


def get_all_contracts(user_id: str, status=None):
    with get_connection() as conn, conn.cursor() as cur:
        if status:
            cur.execute(
                "SELECT * FROM contracts WHERE user_id = %s AND status = %s ORDER BY uploaded_at DESC",
                (user_id, status),
            )
        else:
            cur.execute(
                "SELECT * FROM contracts WHERE user_id = %s ORDER BY uploaded_at DESC",
                (user_id,),
            )
        return cur.fetchall()


def update_contract_status(contract_id: str, user_id: str, status: str):
    if status not in ("processing", "ready", "failed"):
        raise ValueError("Invalid contract status.")
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE contracts SET status = %s, updated_at = %s WHERE id = %s AND user_id = %s",
            (status, get_timestamp(), contract_id, user_id),
        )
        conn.commit()
        return cur.rowcount > 0


def update_contract_metadata(contract_id: str, user_id: str, renewal_date=None, contract_end_date=None):
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE contracts SET renewal_date = %s, contract_end_date = %s, updated_at = %s WHERE id = %s AND user_id = %s",
            (renewal_date, contract_end_date, get_timestamp(), contract_id, user_id),
        )
        conn.commit()
        return cur.rowcount > 0


def delete_contract(contract_id: str, user_id: str):
    contract = get_contract(contract_id, user_id)
    if not contract:
        return False

    file_path = contract.get("file_path")
    namespace = contract.get("vectorstore_path") or contract.get("file_hash")

    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "DELETE FROM contracts WHERE id = %s AND user_id = %s",
            (contract_id, user_id),
        )
        conn.commit()
        deleted = cur.rowcount > 0

    if deleted:
        if file_path:
            try:
                from supabase_storage import delete_pdf
                delete_pdf(file_path)
            except Exception as exc:
                print(f"[delete_contract] Supabase cleanup warning: {exc}")

        if namespace:
            try:
                from rag.embeddings import get_pinecone_client, INDEX_NAME
                pc = get_pinecone_client()
                idx = pc.Index(INDEX_NAME)
                idx.delete(delete_all=True, namespace=namespace)
            except Exception as exc:
                print(f"[delete_contract] Pinecone cleanup warning: {exc}")

    return deleted


# ==========================================
# PAYMENT OPERATIONS
# ==========================================

def add_contract_payment(
    contract_id: str,
    user_id: str,
    amount: float,
    due_date=None,
    description=None,
    currency="INR",
    status="pending",
    paid_at=None,
):
    if amount < 0:
        raise ValueError("Payment amount cannot be negative.")
    if status not in ("pending", "paid"):
        raise ValueError("Payment status must be 'pending' or 'paid'.")

    payment_id = str(uuid.uuid4())
    ts = get_timestamp()
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM contracts WHERE id = %s AND user_id = %s",
            (contract_id, user_id),
        )
        if not cur.fetchone():
            raise ValueError(f"Contract {contract_id} does not exist for this user.")
        cur.execute("""
            INSERT INTO contract_payments (
                id, contract_id, description, amount, currency, due_date,
                status, paid_at, created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (
            payment_id, contract_id, description, amount, currency, due_date,
            status, paid_at, ts, ts,
        ))
        conn.commit()
    return payment_id


def get_contract_payments(contract_id: str, user_id: str):
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM contracts WHERE id = %s AND user_id = %s",
            (contract_id, user_id),
        )
        if not cur.fetchone():
            raise PermissionError("Contract not found or not owned by user.")
        cur.execute(
            "SELECT * FROM contract_payments WHERE contract_id = %s ORDER BY due_date ASC",
            (contract_id,),
        )
        return cur.fetchall()


def update_payment_status(payment_id: str, user_id: str, status: str, paid_at=None):
    if status not in ("pending", "paid"):
        raise ValueError("Payment status must be 'pending' or 'paid'.")
    if status == "paid" and paid_at is None:
        paid_at = get_timestamp()
    if status == "pending":
        paid_at = None
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""
            UPDATE contract_payments p
            SET status = %s, paid_at = %s, updated_at = %s
            FROM contracts c
            WHERE p.id = %s
              AND p.contract_id = c.id
              AND c.user_id = %s
        """, (status, paid_at, get_timestamp(), payment_id, user_id))
        conn.commit()
        return cur.rowcount > 0


def get_payment_due_contract_count(user_id: str, as_of_date=None):
    as_of_date = as_of_date or date.today().isoformat()
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT COUNT(DISTINCT p.contract_id) AS total
            FROM contract_payments p
            JOIN contracts c ON c.id = p.contract_id
            WHERE c.user_id = %s
              AND p.status = 'pending'
              AND p.due_date IS NOT NULL
              AND (p.due_date)::date <= (%s)::date
        """, (user_id, as_of_date))
        return cur.fetchone()["total"]


def save_extracted_contract_details(contract_id: str, user_id: str, details: dict):
    renewal_date = details.get("renewal_date")
    contract_end_date = details.get("contract_end_date")

    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM contracts WHERE id = %s AND user_id = %s",
            (contract_id, user_id),
        )
        if not cur.fetchone():
            raise ValueError(f"Contract {contract_id} does not exist for this user.")

        cur.execute(
            "UPDATE contracts SET renewal_date = %s, contract_end_date = %s, updated_at = %s WHERE id = %s",
            (renewal_date, contract_end_date, get_timestamp(), contract_id),
        )
        cur.execute(
            "DELETE FROM contract_payments WHERE contract_id = %s",
            (contract_id,),
        )

        for payment in details.get("payments", []):
            amount = float(payment["amount"])
            if amount < 0:
                continue
            status = payment.get("status", "pending")
            if status not in ("pending", "paid"):
                status = "pending"
            cur.execute("""
                INSERT INTO contract_payments (
                    id, contract_id, description, amount, currency, due_date,
                    status, paid_at, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (
                str(uuid.uuid4()),
                contract_id,
                payment.get("description"),
                amount,
                (payment.get("currency") or "INR").upper(),
                payment.get("due_date"),
                status,
                payment.get("paid_at"),
                get_timestamp(),
                get_timestamp(),
            ))
        conn.commit()
    return True


# ==========================================
# DASHBOARD COUNTS (user-scoped)
# ==========================================

def get_new_contract_count(user_id: str, days=7):
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT COUNT(*) AS total FROM contracts
            WHERE user_id = %s
              AND uploaded_at >= %s
              AND NOT (status = 'failed' AND file_hash IS NULL)
        """, (user_id, cutoff))
        return cur.fetchone()["total"]


def get_upcoming_renewal_count(user_id: str, days=30, as_of_date=None):
    d = date.fromisoformat(as_of_date) if isinstance(as_of_date, str) else (as_of_date or date.today())
    end_date = (d + timedelta(days=days)).isoformat()
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT COUNT(*) AS total FROM contracts
            WHERE user_id = %s
              AND renewal_date IS NOT NULL
              AND (renewal_date)::date BETWEEN %s::date AND %s::date
        """, (user_id, d.isoformat(), end_date))
        return cur.fetchone()["total"]


def get_dashboard_payments(user_id: str):
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""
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
            WHERE c.user_id = %s
            ORDER BY
                CASE WHEN p.due_date IS NULL THEN 1 ELSE 0 END,
                (p.due_date)::date ASC
        """, (user_id,))
        return cur.fetchall()


# Initialize when imported
init_db()