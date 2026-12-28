import hashlib
import sqlite3
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path


# ==========================================
# DATABASE CONFIGURATION
# ==========================================

DB_PATH = Path(__file__).parent / "chat.db"


def get_connection():
    """Create and return a SQLite database connection."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_timestamp():
    """Return the current UTC timestamp as an ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat()


def calculate_file_hash(file_path):
    """Return the SHA-256 hash of a file, reading it in small blocks."""
    sha256 = hashlib.sha256()
    with open(file_path, "rb") as file:
        for block in iter(lambda: file.read(1024 * 1024), b""):
            sha256.update(block)
    return sha256.hexdigest()


# ==========================================
# INITIALIZE DATABASE + SAFE MIGRATION
# ==========================================

def init_db():
    """Create tables and migrate legacy chat PDFs into the contract library."""
    with get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS chats (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL DEFAULT 'New Chat',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (chat_id) REFERENCES chats(id) ON DELETE CASCADE
            )
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_messages_chat_id
            ON messages(chat_id)
        """)

        # Retained temporarily for backward compatibility during migration.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS chat_documents (
                id TEXT PRIMARY KEY,
                chat_id TEXT NOT NULL UNIQUE,
                filename TEXT NOT NULL,
                file_path TEXT NOT NULL,
                vectorstore_path TEXT NOT NULL,
                uploaded_at TEXT NOT NULL,
                FOREIGN KEY (chat_id) REFERENCES chats(id) ON DELETE CASCADE
            )
        """)

        # Central library: contracts are independent of chat ownership.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS contracts (
                id TEXT PRIMARY KEY,
                filename TEXT NOT NULL,
                file_path TEXT NOT NULL,
                vectorstore_path TEXT NOT NULL,
                file_hash TEXT UNIQUE,
                uploaded_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'processing'
                    CHECK(status IN ('processing', 'ready', 'failed')),
                renewal_date TEXT,
                contract_end_date TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_contracts_uploaded_at
            ON contracts(uploaded_at)
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_contracts_status
            ON contracts(status)
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_contracts_renewal_date
            ON contracts(renewal_date)
        """)

        # Separate table because one contract may have multiple payment milestones.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS contract_payments (
                id TEXT PRIMARY KEY,
                contract_id TEXT NOT NULL,
                description TEXT,
                amount REAL NOT NULL CHECK(amount >= 0),
                currency TEXT NOT NULL DEFAULT 'INR',
                due_date TEXT,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending', 'paid')),
                paid_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (contract_id) REFERENCES contracts(id) ON DELETE CASCADE
            )
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_contract_payments_contract_id
            ON contract_payments(contract_id)
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_contract_payments_due_date
            ON contract_payments(due_date, status)
        """)

        # Migrate existing chat_documents once. The old table is intentionally
        # retained until the new upload and retrieval workflow has been verified.
        legacy_documents = conn.execute(
            "SELECT * FROM chat_documents"
        ).fetchall()
        for document in legacy_documents:
            file_hash = None
            old_file_path = Path(document["file_path"])
            if old_file_path.is_file():
                try:
                    file_hash = calculate_file_hash(old_file_path)
                except OSError:
                    # Keep the legacy record even if its original file is unavailable.
                    pass

            now = get_timestamp()
            conn.execute("""
                INSERT OR IGNORE INTO contracts (
                    id, filename, file_path, vectorstore_path, file_hash,
                    uploaded_at, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'ready', ?, ?)
            """, (
                document["id"],
                document["filename"],
                document["file_path"],
                document["vectorstore_path"],
                file_hash,
                document["uploaded_at"],
                now,
                now,
            ))


# ==========================================
# CHAT OPERATIONS
# ==========================================

def create_chat(title="New Chat"):
    chat_id = str(uuid.uuid4())
    timestamp = get_timestamp()
    with get_connection() as conn:
        conn.execute("""
            INSERT INTO chats (id, title, created_at, updated_at)
            VALUES (?, ?, ?, ?)
        """, (chat_id, title, timestamp, timestamp))
    return chat_id


def get_all_chats():
    with get_connection() as conn:
        chats = conn.execute("""
            SELECT * FROM chats ORDER BY updated_at DESC
        """).fetchall()
    return [dict(chat) for chat in chats]


def get_chat(chat_id):
    with get_connection() as conn:
        chat = conn.execute(
            "SELECT * FROM chats WHERE id = ?", (chat_id,)
        ).fetchone()
    return dict(chat) if chat else None


def rename_chat(chat_id, new_title):
    new_title = new_title.strip()
    if not new_title:
        return False
    with get_connection() as conn:
        cursor = conn.execute("""
            UPDATE chats SET title = ?, updated_at = ? WHERE id = ?
        """, (new_title, get_timestamp(), chat_id))
    return cursor.rowcount > 0


def delete_chat(chat_id):
    """Delete a chat and its messages; central library contracts are untouched."""
    with get_connection() as conn:
        cursor = conn.execute("DELETE FROM chats WHERE id = ?", (chat_id,))
    return cursor.rowcount > 0


def update_chat_timestamp(chat_id):
    with get_connection() as conn:
        conn.execute("""
            UPDATE chats SET updated_at = ? WHERE id = ?
        """, (get_timestamp(), chat_id))


# ==========================================
# MESSAGE OPERATIONS
# ==========================================

def save_message(chat_id, role, content):
    if role not in ("user", "assistant"):
        raise ValueError("Role must be 'user' or 'assistant'.")

    timestamp = get_timestamp()
    with get_connection() as conn:
        chat = conn.execute(
            "SELECT id FROM chats WHERE id = ?", (chat_id,)
        ).fetchone()
        if not chat:
            raise ValueError(f"Chat with ID {chat_id} does not exist.")

        conn.execute("""
            INSERT INTO messages (chat_id, role, content, created_at)
            VALUES (?, ?, ?, ?)
        """, (chat_id, role, content, timestamp))
        conn.execute("""
            UPDATE chats SET updated_at = ? WHERE id = ?
        """, (timestamp, chat_id))


def get_chat_messages(chat_id):
    with get_connection() as conn:
        messages = conn.execute("""
            SELECT id, chat_id, role, content, created_at
            FROM messages WHERE chat_id = ? ORDER BY id ASC
        """, (chat_id,)).fetchall()
    return [dict(message) for message in messages]


# ==========================================
# CENTRAL CONTRACT LIBRARY OPERATIONS
# ==========================================

def get_contract_by_hash(file_hash):
    """Return an existing contract with this SHA-256 hash, if any."""
    with get_connection() as conn:
        contract = conn.execute(
            "SELECT * FROM contracts WHERE file_hash = ?", (file_hash,)
        ).fetchone()
    return dict(contract) if contract else None


def save_contract(
    filename,
    file_path,
    vectorstore_path,
    file_hash,
    status="processing",
    renewal_date=None,
    contract_end_date=None,
):
    """Insert a library contract, or return the existing ID for a duplicate hash."""
    if not file_hash:
        raise ValueError("file_hash is required for library uploads.")
    if status not in ("processing", "ready", "failed"):
        raise ValueError("Invalid contract status.")

    existing = get_contract_by_hash(file_hash)
    if existing:
        return existing["id"], False

    contract_id = str(uuid.uuid4())
    timestamp = get_timestamp()
    with get_connection() as conn:
        conn.execute("""
            INSERT INTO contracts (
                id, filename, file_path, vectorstore_path, file_hash,
                uploaded_at, status, renewal_date, contract_end_date,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            contract_id, filename, str(file_path), str(vectorstore_path),
            file_hash, timestamp, status, renewal_date, contract_end_date,
            timestamp, timestamp,
        ))
    return contract_id, True


def get_contract(contract_id):
    with get_connection() as conn:
        contract = conn.execute(
            "SELECT * FROM contracts WHERE id = ?", (contract_id,)
        ).fetchone()
    return dict(contract) if contract else None


def get_all_contracts(status=None):
    """Return contracts newest first; optionally filter by processing status."""
    with get_connection() as conn:
        if status:
            contracts = conn.execute("""
                SELECT * FROM contracts WHERE status = ?
                ORDER BY uploaded_at DESC
            """, (status,)).fetchall()
        else:
            contracts = conn.execute(
                "SELECT * FROM contracts ORDER BY uploaded_at DESC"
            ).fetchall()
    return [dict(contract) for contract in contracts]


def update_contract_status(contract_id, status):
    if status not in ("processing", "ready", "failed"):
        raise ValueError("Invalid contract status.")
    with get_connection() as conn:
        cursor = conn.execute("""
            UPDATE contracts SET status = ?, updated_at = ? WHERE id = ?
        """, (status, get_timestamp(), contract_id))
    return cursor.rowcount > 0


def update_contract_metadata(
    contract_id, renewal_date=None, contract_end_date=None
):
    """Update extracted or manually corrected contract dates."""
    with get_connection() as conn:
        cursor = conn.execute("""
            UPDATE contracts
            SET renewal_date = ?, contract_end_date = ?, updated_at = ?
            WHERE id = ?
        """, (renewal_date, contract_end_date, get_timestamp(), contract_id))
    return cursor.rowcount > 0


def delete_contract(contract_id):
    """Delete a contract record, its payment rows, and its central storage files."""
    contract = get_contract(contract_id)
    if not contract:
        return False

    # Only delete central-library files (never touch unrelated files)
    file_path = contract.get("file_path")
    vectorstore_path = contract.get("vectorstore_path")

    with get_connection() as conn:
        cursor = conn.execute(
            "DELETE FROM contracts WHERE id = ?", (contract_id,)
        )
    deleted = cursor.rowcount > 0

    if deleted:
        import shutil
        # Remove PDF file + parent hash directory if under contract_library/contracts
        if file_path:
            p = Path(file_path)
            if p.exists() and "contract_library" in p.parts:
                try:
                    # Delete the file's hash folder so no orphan remains
                    parent = p.parent
                    if parent.name and parent.parent.name == "contracts":
                        shutil.rmtree(parent, ignore_errors=True)
                    else:
                        p.unlink(missing_ok=True)
                except OSError:
                    pass

        # Remove FAISS index directory if under contract_library/vectorstores
        if vectorstore_path:
            v = Path(vectorstore_path)
            if v.exists() and "contract_library" in v.parts:
                try:
                    shutil.rmtree(v, ignore_errors=True)
                except OSError:
                    pass

    return deleted


# ==========================================
# CONTRACT PAYMENT OPERATIONS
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
    timestamp = get_timestamp()
    with get_connection() as conn:
        contract = conn.execute(
            "SELECT id FROM contracts WHERE id = ?", (contract_id,)
        ).fetchone()
        if not contract:
            raise ValueError(f"Contract with ID {contract_id} does not exist.")
        conn.execute("""
            INSERT INTO contract_payments (
                id, contract_id, description, amount, currency, due_date,
                status, paid_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            payment_id, contract_id, description, amount, currency, due_date,
            status, paid_at, timestamp, timestamp,
        ))
    return payment_id


def get_contract_payments(contract_id):
    with get_connection() as conn:
        payments = conn.execute("""
            SELECT * FROM contract_payments
            WHERE contract_id = ? ORDER BY due_date ASC
        """, (contract_id,)).fetchall()
    return [dict(payment) for payment in payments]


def update_payment_status(payment_id, status, paid_at=None):
    if status not in ("pending", "paid"):
        raise ValueError("Payment status must be 'pending' or 'paid'.")
    if status == "paid" and paid_at is None:
        paid_at = get_timestamp()
    if status == "pending":
        paid_at = None
    with get_connection() as conn:
        cursor = conn.execute("""
            UPDATE contract_payments
            SET status = ?, paid_at = ?, updated_at = ?
            WHERE id = ?
        """, (status, paid_at, get_timestamp(), payment_id))
    return cursor.rowcount > 0


def get_payment_due_contract_count(as_of_date=None):
    """Count distinct contracts with unpaid payments due on/before a date."""
    as_of_date = as_of_date or date.today().isoformat()
    with get_connection() as conn:
        row = conn.execute("""
            SELECT COUNT(DISTINCT contract_id) AS total
            FROM contract_payments
            WHERE status = 'pending'
              AND due_date IS NOT NULL
              AND date(due_date) <= date(?)
        """, (as_of_date,)).fetchone()
    return row["total"]


def save_extracted_contract_details(contract_id, details):
    """Persist Gemini-extracted contract dates and payment milestones atomically."""
    renewal_date = details.get("renewal_date")
    contract_end_date = details.get("contract_end_date")

    with get_connection() as conn:
        contract = conn.execute(
            "SELECT id FROM contracts WHERE id = ?", (contract_id,)
        ).fetchone()
        if not contract:
            raise ValueError(f"Contract with ID {contract_id} does not exist.")

        conn.execute("""
            UPDATE contracts
            SET renewal_date = ?, contract_end_date = ?, updated_at = ?
            WHERE id = ?
        """, (renewal_date, contract_end_date, get_timestamp(), contract_id))

        # Replace prior extracted milestones to avoid duplicates on reprocessing.
        conn.execute(
            "DELETE FROM contract_payments WHERE contract_id = ?",
            (contract_id,)
        )

        for payment in details.get("payments", []):
            amount = float(payment["amount"])
            if amount < 0:
                continue

            status = payment.get("status", "pending")
            if status not in ("pending", "paid"):
                status = "pending"

            conn.execute("""
                INSERT INTO contract_payments (
                    id, contract_id, description, amount, currency, due_date,
                    status, paid_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
    return True


# ==========================================
# DASHBOARD COUNTS
# ==========================================

def get_new_contract_count(days=7):
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    with get_connection() as conn:
        row = conn.execute("""
            SELECT COUNT(*) AS total FROM contracts
            WHERE uploaded_at >= ?
              AND NOT (status = 'failed' AND file_hash IS NULL)
        """, (cutoff,)).fetchone()
    return row["total"]


def get_upcoming_renewal_count(days=30, as_of_date=None):
    as_of_date = date.fromisoformat(as_of_date) if isinstance(as_of_date, str) else (as_of_date or date.today())
    end_date = (as_of_date + timedelta(days=days)).isoformat()
    with get_connection() as conn:
        row = conn.execute("""
            SELECT COUNT(*) AS total FROM contracts
            WHERE renewal_date IS NOT NULL
              AND date(renewal_date) BETWEEN date(?) AND date(?)
        """, (as_of_date.isoformat(), end_date)).fetchone()
    return row["total"]


# ==========================================
# LEGACY CHAT DOCUMENT OPERATIONS
# Retained temporarily so the current frontend/backend keep working.
# New uploads will move to save_contract() in a later step.
# ==========================================

def save_chat_document(chat_id, filename, file_path, vectorstore_path):
    document_id = str(uuid.uuid4())
    timestamp = get_timestamp()
    with get_connection() as conn:
        chat = conn.execute(
            "SELECT id FROM chats WHERE id = ?", (chat_id,)
        ).fetchone()
        if not chat:
            raise ValueError(f"Chat with ID {chat_id} does not exist.")
        conn.execute("""
            INSERT INTO chat_documents (
                id, chat_id, filename, file_path, vectorstore_path, uploaded_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(chat_id) DO UPDATE SET
                id = excluded.id,
                filename = excluded.filename,
                file_path = excluded.file_path,
                vectorstore_path = excluded.vectorstore_path,
                uploaded_at = excluded.uploaded_at
        """, (document_id, chat_id, filename, file_path, vectorstore_path, timestamp))
        conn.execute(
            "UPDATE chats SET updated_at = ? WHERE id = ?",
            (timestamp, chat_id),
        )
    return document_id


def get_chat_document(chat_id):
    with get_connection() as conn:
        document = conn.execute(
            "SELECT * FROM chat_documents WHERE chat_id = ?", (chat_id,)
        ).fetchone()
    return dict(document) if document else None


def remove_chat_document(chat_id):
    with get_connection() as conn:
        cursor = conn.execute(
            "DELETE FROM chat_documents WHERE chat_id = ?", (chat_id,)
        )
    return cursor.rowcount > 0


# Initialize when imported, as in the existing application.
init_db()
