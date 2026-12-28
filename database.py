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
    """Create and return a Postgres (Neon) connection with dict rows."""
    return psycopg.connect(DATABASE_URL, row_factory=dict_row)


def get_timestamp():
    """Return the current UTC timestamp as an ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat()


def calculate_file_hash(file_path):
    sha256 = hashlib.sha256()
    with open(file_path, "rb") as file:
        for block in iter(lambda: file.read(1024 * 1024), b""):
            sha256.update(block)
    return sha256.hexdigest()


# ==========================================
# INITIALIZE DATABASE
# ==========================================

def init_db():
    """Create tables if they don't exist (idempotent)."""
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS chats (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL DEFAULT 'New Chat',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id SERIAL PRIMARY KEY,
                chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        cur.execute("""
            CREATE INDEX IF NOT EXISTS idx_messages_chat_id
            ON messages(chat_id)
        """)

        # Legacy table retained for compatibility (unused by new flow).
        cur.execute("""
            CREATE TABLE IF NOT EXISTS chat_documents (
                id TEXT PRIMARY KEY,
                chat_id TEXT NOT NULL UNIQUE REFERENCES chats(id) ON DELETE CASCADE,
                filename TEXT NOT NULL,
                file_path TEXT NOT NULL,
                vectorstore_path TEXT NOT NULL,
                uploaded_at TEXT NOT NULL
            )
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS contracts (
                id TEXT PRIMARY KEY,
                filename TEXT NOT NULL,
                file_path TEXT NOT NULL,
                vectorstore_path TEXT NOT NULL,
                file_hash TEXT UNIQUE,
                uploaded_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'processing'
                    CHECK (status IN ('processing', 'ready', 'failed')),
                renewal_date TEXT,
                contract_end_date TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        cur.execute("""
            CREATE INDEX IF NOT EXISTS idx_contracts_uploaded_at
            ON contracts(uploaded_at)
        """)
        cur.execute("""
            CREATE INDEX IF NOT EXISTS idx_contracts_status
            ON contracts(status)
        """)
        cur.execute("""
            CREATE INDEX IF NOT EXISTS idx_contracts_renewal_date
            ON contracts(renewal_date)
        """)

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
        cur.execute("""
            CREATE INDEX IF NOT EXISTS idx_contract_payments_contract_id
            ON contract_payments(contract_id)
        """)
        cur.execute("""
            CREATE INDEX IF NOT EXISTS idx_contract_payments_due_date
            ON contract_payments(due_date, status)
        """)
        conn.commit()


# ==========================================
# CHAT OPERATIONS
# ==========================================

def create_chat(title="New Chat"):
    chat_id = str(uuid.uuid4())
    ts = get_timestamp()
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO chats (id, title, created_at, updated_at) VALUES (%s, %s, %s, %s)",
            (chat_id, title, ts, ts),
        )
        conn.commit()
    return chat_id


def get_all_chats():
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM chats ORDER BY updated_at DESC")
        return cur.fetchall()


def get_chat(chat_id):
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM chats WHERE id = %s", (chat_id,))
        return cur.fetchone()


def rename_chat(chat_id, new_title):
    new_title = new_title.strip()
    if not new_title:
        return False
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE chats SET title = %s, updated_at = %s WHERE id = %s",
            (new_title, get_timestamp(), chat_id),
        )
        conn.commit()
        return cur.rowcount > 0


def delete_chat(chat_id):
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM chats WHERE id = %s", (chat_id,))
        conn.commit()
        return cur.rowcount > 0


def update_chat_timestamp(chat_id):
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE chats SET updated_at = %s WHERE id = %s",
            (get_timestamp(), chat_id),
        )
        conn.commit()


# ==========================================
# MESSAGE OPERATIONS
# ==========================================

def save_message(chat_id, role, content):
    if role not in ("user", "assistant"):
        raise ValueError("Role must be 'user' or 'assistant'.")
    ts = get_timestamp()
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM chats WHERE id = %s", (chat_id,))
        if not cur.fetchone():
            raise ValueError(f"Chat with ID {chat_id} does not exist.")
        cur.execute(
            "INSERT INTO messages (chat_id, role, content, created_at) VALUES (%s, %s, %s, %s)",
            (chat_id, role, content, ts),
        )
        cur.execute("UPDATE chats SET updated_at = %s WHERE id = %s", (ts, chat_id))
        conn.commit()


def get_chat_messages(chat_id):
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, chat_id, role, content, created_at FROM messages WHERE chat_id = %s ORDER BY id ASC",
            (chat_id,),
        )
        return cur.fetchall()


# ==========================================
# CONTRACT OPERATIONS
# ==========================================

def get_contract_by_hash(file_hash):
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM contracts WHERE file_hash = %s", (file_hash,))
        return cur.fetchone()


def save_contract(
    filename,
    file_path,
    vectorstore_path,
    file_hash,
    status="processing",
    renewal_date=None,
    contract_end_date=None,
):
    if not file_hash:
        raise ValueError("file_hash is required for library uploads.")
    if status not in ("processing", "ready", "failed"):
        raise ValueError("Invalid contract status.")

    existing = get_contract_by_hash(file_hash)
    if existing:
        return existing["id"], False

    contract_id = str(uuid.uuid4())
    ts = get_timestamp()
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO contracts (
                id, filename, file_path, vectorstore_path, file_hash,
                uploaded_at, status, renewal_date, contract_end_date,
                created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (
            contract_id, filename, str(file_path), str(vectorstore_path),
            file_hash, ts, status, renewal_date, contract_end_date, ts, ts,
        ))
        conn.commit()
    return contract_id, True


def get_contract(contract_id):
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM contracts WHERE id = %s", (contract_id,))
        return cur.fetchone()


def get_all_contracts(status=None):
    with get_connection() as conn, conn.cursor() as cur:
        if status:
            cur.execute(
                "SELECT * FROM contracts WHERE status = %s ORDER BY uploaded_at DESC",
                (status,),
            )
        else:
            cur.execute("SELECT * FROM contracts ORDER BY uploaded_at DESC")
        return cur.fetchall()


def update_contract_status(contract_id, status):
    if status not in ("processing", "ready", "failed"):
        raise ValueError("Invalid contract status.")
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE contracts SET status = %s, updated_at = %s WHERE id = %s",
            (status, get_timestamp(), contract_id),
        )
        conn.commit()
        return cur.rowcount > 0


def update_contract_metadata(contract_id, renewal_date=None, contract_end_date=None):
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""
            UPDATE contracts
            SET renewal_date = %s, contract_end_date = %s, updated_at = %s
            WHERE id = %s
        """, (renewal_date, contract_end_date, get_timestamp(), contract_id))
        conn.commit()
        return cur.rowcount > 0


def delete_contract(contract_id):
    """Delete DB row, payments, local PDF folder, and the Pinecone namespace."""
    contract = get_contract(contract_id)
    if not contract:
        return False

    file_path = contract.get("file_path")
    namespace = contract.get("vectorstore_path") or contract.get("file_hash")

    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM contracts WHERE id = %s", (contract_id,))
        conn.commit()
        deleted = cur.rowcount > 0

    if deleted:
        # 1. Remove local PDF folder if under contract_library
        if file_path:
            p = Path(file_path)
            if p.exists() and "contract_library" in p.parts:
                import shutil
                parent = p.parent
                try:
                    if parent.parent.name == "contracts":
                        shutil.rmtree(parent, ignore_errors=True)
                    else:
                        p.unlink(missing_ok=True)
                except OSError:
                    pass

        # 2. Delete Pinecone namespace (best-effort)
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
# PAYMENTS
# ==========================================

def add_contract_payment(
    contract_id,
    amount,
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
        cur.execute("SELECT id FROM contracts WHERE id = %s", (contract_id,))
        if not cur.fetchone():
            raise ValueError(f"Contract with ID {contract_id} does not exist.")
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


def get_contract_payments(contract_id):
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT * FROM contract_payments WHERE contract_id = %s ORDER BY due_date ASC",
            (contract_id,),
        )
        return cur.fetchall()


def update_payment_status(payment_id, status, paid_at=None):
    if status not in ("pending", "paid"):
        raise ValueError("Payment status must be 'pending' or 'paid'.")
    if status == "paid" and paid_at is None:
        paid_at = get_timestamp()
    if status == "pending":
        paid_at = None
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE contract_payments SET status = %s, paid_at = %s, updated_at = %s WHERE id = %s",
            (status, paid_at, get_timestamp(), payment_id),
        )
        conn.commit()
        return cur.rowcount > 0


def get_payment_due_contract_count(as_of_date=None):
    as_of_date = as_of_date or date.today().isoformat()
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT COUNT(DISTINCT contract_id) AS total
            FROM contract_payments
            WHERE status = 'pending'
              AND due_date IS NOT NULL
              AND (due_date)::date <= (%s)::date
        """, (as_of_date,))
        return cur.fetchone()["total"]


def save_extracted_contract_details(contract_id, details):
    renewal_date = details.get("renewal_date")
    contract_end_date = details.get("contract_end_date")

    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM contracts WHERE id = %s", (contract_id,))
        if not cur.fetchone():
            raise ValueError(f"Contract with ID {contract_id} does not exist.")

        cur.execute("""
            UPDATE contracts
            SET renewal_date = %s, contract_end_date = %s, updated_at = %s
            WHERE id = %s
        """, (renewal_date, contract_end_date, get_timestamp(), contract_id))

        cur.execute("DELETE FROM contract_payments WHERE contract_id = %s", (contract_id,))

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
# DASHBOARD COUNTS
# ==========================================

def get_new_contract_count(days=7):
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT COUNT(*) AS total FROM contracts
            WHERE uploaded_at >= %s
              AND NOT (status = 'failed' AND file_hash IS NULL)
        """, (cutoff,))
        return cur.fetchone()["total"]


def get_upcoming_renewal_count(days=30, as_of_date=None):
    d = date.fromisoformat(as_of_date) if isinstance(as_of_date, str) else (as_of_date or date.today())
    end_date = (d + timedelta(days=days)).isoformat()
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT COUNT(*) AS total FROM contracts
            WHERE renewal_date IS NOT NULL
              AND (renewal_date)::date BETWEEN %s::date AND %s::date
        """, (d.isoformat(), end_date))
        return cur.fetchone()["total"]


def get_dashboard_payments():
    """Payments joined with contract filenames, ordered for the dashboard."""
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
            ORDER BY
                CASE WHEN p.due_date IS NULL THEN 1 ELSE 0 END,
                (p.due_date)::date ASC
        """)
        return cur.fetchall()


# ==========================================
# LEGACY CHAT DOCUMENT OPERATIONS
# ==========================================

def save_chat_document(chat_id, filename, file_path, vectorstore_path):
    document_id = str(uuid.uuid4())
    ts = get_timestamp()
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM chats WHERE id = %s", (chat_id,))
        if not cur.fetchone():
            raise ValueError(f"Chat with ID {chat_id} does not exist.")
        cur.execute("""
            INSERT INTO chat_documents (id, chat_id, filename, file_path, vectorstore_path, uploaded_at)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (chat_id) DO UPDATE SET
                id = EXCLUDED.id,
                filename = EXCLUDED.filename,
                file_path = EXCLUDED.file_path,
                vectorstore_path = EXCLUDED.vectorstore_path,
                uploaded_at = EXCLUDED.uploaded_at
        """, (document_id, chat_id, filename, file_path, vectorstore_path, ts))
        cur.execute("UPDATE chats SET updated_at = %s WHERE id = %s", (ts, chat_id))
        conn.commit()
    return document_id


def get_chat_document(chat_id):
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM chat_documents WHERE chat_id = %s", (chat_id,))
        return cur.fetchone()


def remove_chat_document(chat_id):
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM chat_documents WHERE chat_id = %s", (chat_id,))
        conn.commit()
        return cur.rowcount > 0


# Initialize when imported
init_db()