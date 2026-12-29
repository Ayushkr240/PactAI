"""
supabase_storage.py — Supabase Storage for contract PDFs.
Uses the service_role key (backend only; never expose to the frontend).
"""

import os
from dotenv import load_dotenv
from supabase import create_client

load_dotenv()

SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_SERVICE_KEY = os.environ["SUPABASE_SERVICE_KEY"]
SUPABASE_BUCKET = os.environ.get("SUPABASE_BUCKET", "contracts")


def get_supabase():
    return create_client(SUPABASE_URL, SUPABASE_SERVICE_KEY)


def upload_pdf(key: str, pdf_bytes: bytes) -> bool:
    """Upload PDF bytes to Supabase Storage under the given key."""
    sb = get_supabase()
    sb.storage.from_(SUPABASE_BUCKET).upload(
        path=key,
        file=pdf_bytes,
        file_options={"content-type": "application/pdf", "upsert": "true"},
    )
    return True


def download_pdf(key: str) -> bytes:
    """Download PDF bytes from Supabase Storage."""
    sb = get_supabase()
    return sb.storage.from_(SUPABASE_BUCKET).download(key)


def delete_pdf(key: str) -> bool:
    """Delete a PDF from Supabase Storage."""
    sb = get_supabase()
    sb.storage.from_(SUPABASE_BUCKET).remove([key])
    return True