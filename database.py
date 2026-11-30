
import sqlite3
import uuid
from pathlib import Path
from datetime import datetime, timezone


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
    """Return current UTC timestamp."""
    return datetime.now(timezone.utc).isoformat()


# ==========================================
# INITIALIZE DATABASE
# ==========================================

def init_db():
    """Create database tables if they don't exist."""

    with get_connection() as conn:

        # Chats table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS chats (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL DEFAULT 'New Chat',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        # Messages table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,

                FOREIGN KEY (chat_id)
                    REFERENCES chats(id)
                    ON DELETE CASCADE
            )
        """)

        # Index for faster message retrieval
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_messages_chat_id
            ON messages(chat_id)
        """)


# ==========================================
# CHAT OPERATIONS
# ==========================================

def create_chat(title="New Chat"):
    """Create a new conversation and return its ID."""

    chat_id = str(uuid.uuid4())
    timestamp = get_timestamp()

    with get_connection() as conn:
        conn.execute("""
            INSERT INTO chats (id, title, created_at, updated_at)
            VALUES (?, ?, ?, ?)
        """, (chat_id, title, timestamp, timestamp))

    return chat_id


def get_all_chats():
    """Return all chats ordered by most recently updated."""

    with get_connection() as conn:
        chats = conn.execute("""
            SELECT *
            FROM chats
            ORDER BY updated_at DESC
        """).fetchall()

    return [dict(chat) for chat in chats]


def get_chat(chat_id):
    """Return details of a specific chat."""

    with get_connection() as conn:
        chat = conn.execute("""
            SELECT *
            FROM chats
            WHERE id = ?
        """, (chat_id,)).fetchone()

    return dict(chat) if chat else None


def rename_chat(chat_id, new_title):
    """Rename an existing conversation."""

    new_title = new_title.strip()

    if not new_title:
        return False

    with get_connection() as conn:
        cursor = conn.execute("""
            UPDATE chats
            SET title = ?, updated_at = ?
            WHERE id = ?
        """, (new_title, get_timestamp(), chat_id))

    return cursor.rowcount > 0


def delete_chat(chat_id):
    """Delete a conversation and all its messages."""

    with get_connection() as conn:
        cursor = conn.execute("""
            DELETE FROM chats
            WHERE id = ?
        """, (chat_id,))

    return cursor.rowcount > 0


def update_chat_timestamp(chat_id):
    """Update the last activity timestamp of a conversation."""

    with get_connection() as conn:
        conn.execute("""
            UPDATE chats
            SET updated_at = ?
            WHERE id = ?
        """, (get_timestamp(), chat_id))


# ==========================================
# MESSAGE OPERATIONS
# ==========================================

def save_message(chat_id, role, content):
    """Save a message to a conversation."""

    if role not in ("user", "assistant"):
        raise ValueError("Role must be 'user' or 'assistant'.")

    timestamp = get_timestamp()

    with get_connection() as conn:

        # Verify chat exists
        chat = conn.execute("""
            SELECT id
            FROM chats
            WHERE id = ?
        """, (chat_id,)).fetchone()

        if not chat:
            raise ValueError(f"Chat with ID {chat_id} does not exist.")

        # Insert message
        conn.execute("""
            INSERT INTO messages (chat_id, role, content, created_at)
            VALUES (?, ?, ?, ?)
        """, (chat_id, role, content, timestamp))

        # Update chat activity
        conn.execute("""
            UPDATE chats
            SET updated_at = ?
            WHERE id = ?
        """, (timestamp, chat_id))


def get_chat_messages(chat_id):
    """Return all messages belonging to a chat in chronological order."""

    with get_connection() as conn:
        messages = conn.execute("""
            SELECT id, chat_id, role, content, created_at
            FROM messages
            WHERE chat_id = ?
            ORDER BY id ASC
        """, (chat_id,)).fetchall()

    return [dict(message) for message in messages]


# ==========================================
# INITIALIZE ON IMPORT
# ==========================================

init_db()
