"""
uploads.py — user-scoped central PDF upload pipeline backed by Supabase Storage.

PDFs are stored in Supabase Storage under key: <user_id>/<file_hash>/<filename>.
Embeddings live in Pinecone under namespace: <user_id>_<file_hash>.
Metadata/payments live in Neon Postgres.
"""

import hashlib
import tempfile
from pathlib import Path

import database
from backend import extract_contract_details
from rag.loader import load_and_split_pdf
from rag.embeddings import create_vector_store
from supabase_storage import upload_pdf, download_pdf


def _extract_from_bytes(pdf_bytes: bytes) -> dict:
    """Write bytes to a temp file, run extraction, then clean up."""
    tmp = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
    try:
        tmp.write(pdf_bytes)
        tmp.close()
        return extract_contract_details(tmp.name)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def process_uploaded_pdf(
    user_id: str,
    filename: str,
    pdf_bytes: bytes,
    chat_id: str | None = None,
) -> dict:
    # 1. Validate input
    if not pdf_bytes:
        raise ValueError("The uploaded PDF is empty.")
    file_hash = hashlib.sha256(pdf_bytes).hexdigest()
    filename = Path(filename).name
    if not filename.lower().endswith(".pdf"):
        raise ValueError("Only PDF files are supported.")

    # 2. Duplicate check (per user)
    existing_contract = database.get_contract_by_hash(file_hash, user_id)

    if existing_contract:
        if existing_contract["status"] != "ready":
            raise RuntimeError(
                "This PDF already exists in your contract library, "
                f"but its status is '{existing_contract['status']}'. "
                "Please resolve its processing status before uploading again."
            )

        namespace = existing_contract.get("vectorstore_path") or existing_contract.get("file_hash")
        storage_key = existing_contract.get("file_path")

        extraction_error = None
        existing_payments = database.get_contract_payments(existing_contract["id"], user_id)
        if (
            not existing_contract.get("renewal_date")
            and not existing_contract.get("contract_end_date")
            and not existing_payments
        ):
            try:
                extracted_details = _extract_from_bytes(pdf_bytes)
                database.save_extracted_contract_details(
                    existing_contract["id"], user_id, extracted_details
                )
            except Exception as exc:
                extraction_error = str(exc)

        return {
            "document_id": existing_contract["id"],
            "filename": existing_contract["filename"],
            "file_path": storage_key,
            "vectorstore_path": namespace,
            "chunks_count": 0,
            "duplicate": True,
            "extraction_error": extraction_error,
        }

    # 3. Upload PDF to Supabase Storage
    storage_key = f"{user_id}/{file_hash}/{filename}"
    upload_pdf(storage_key, pdf_bytes)

    # 4. Register in Neon (file_path = Supabase storage key, vectorstore_path = Pinecone namespace)
    namespace = f"{user_id}_{file_hash}"

    contract_id, created = database.save_contract(
        user_id=user_id,
        filename=filename,
        file_path=storage_key,
        vectorstore_path=namespace,
        file_hash=file_hash,
        status="processing",
    )

    if not created:
        existing_contract = database.get_contract(contract_id, user_id)
        if existing_contract and existing_contract["status"] == "ready":
            return {
                "document_id": contract_id,
                "filename": existing_contract["filename"],
                "file_path": existing_contract.get("file_path"),
                "vectorstore_path": existing_contract.get("vectorstore_path") or namespace,
                "chunks_count": 0,
                "duplicate": True,
                "extraction_error": None,
            }
        raise RuntimeError("This PDF is already registered but not ready.")

    # 5. Split, embed, upsert to Pinecone + extract metadata
    tmp = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
    try:
        tmp.write(pdf_bytes)
        tmp.close()

        chunks = load_and_split_pdf(tmp.name)
        if not chunks:
            raise ValueError("No readable text found in the uploaded PDF.")

        create_vector_store(chunks, collection_name=namespace)

        extraction_error = None
        try:
            extracted_details = extract_contract_details(tmp.name)
            database.save_extracted_contract_details(contract_id, user_id, extracted_details)
        except Exception as exc:
            extraction_error = str(exc)

        database.update_contract_status(contract_id, user_id, "ready")

    except Exception:
        database.update_contract_status(contract_id, user_id, "failed")
        raise
    finally:
        Path(tmp.name).unlink(missing_ok=True)

    return {
        "document_id": contract_id,
        "filename": filename,
        "file_path": storage_key,
        "vectorstore_path": namespace,
        "chunks_count": len(chunks),
        "duplicate": False,
        "extraction_error": extraction_error,
    }