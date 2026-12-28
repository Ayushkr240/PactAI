"""
uploads.py

Central PDF upload pipeline shared by the FastAPI backend.

Responsibilities:
- Validate the incoming PDF bytes and filename.
- SHA-256 hash + duplicate check against the central contract library.
- Save the PDF under contract_library/contracts/<hash>/.
- Split, embed, and upsert chunks into a Pinecone namespace (<hash>).
- Extract structured dates / payment milestones via Gemini.
- Update Neon contract status.
- Maintain the legacy chat_documents association when chat_id is supplied.
"""

import hashlib
from pathlib import Path

import database
from backend import extract_contract_details
from rag.loader import load_and_split_pdf
from rag.embeddings import create_vector_store


def process_uploaded_pdf(filename: str, pdf_bytes: bytes, chat_id: str | None = None) -> dict:
    # --------------------------------------
    # 1. Validate input and calculate SHA-256
    # --------------------------------------

    if not pdf_bytes:
        raise ValueError("The uploaded PDF is empty.")

    file_hash = hashlib.sha256(pdf_bytes).hexdigest()
    filename = Path(filename).name

    if not filename.lower().endswith(".pdf"):
        raise ValueError("Only PDF files are supported.")

    # --------------------------------------
    # 2. Duplicate check
    # --------------------------------------

    existing_contract = database.get_contract_by_hash(file_hash)

    if existing_contract:
        if existing_contract["status"] != "ready":
            raise RuntimeError(
                "This PDF already exists in the contract library, "
                f"but its status is '{existing_contract['status']}'. "
                "Please resolve that contract's processing status before "
                "uploading it again."
            )

        pdf_path = Path(existing_contract["file_path"])
        namespace = existing_contract.get("vectorstore_path") or existing_contract.get("file_hash")

        if not pdf_path.is_file():
            raise FileNotFoundError(
                f"The existing library PDF is missing: {pdf_path}"
            )

        extraction_error = None
        existing_payments = database.get_contract_payments(existing_contract["id"])
        if (
            not existing_contract.get("renewal_date")
            and not existing_contract.get("contract_end_date")
            and not existing_payments
        ):
            try:
                extracted_details = extract_contract_details(str(pdf_path))
                database.save_extracted_contract_details(
                    existing_contract["id"], extracted_details
                )
            except Exception as exc:
                extraction_error = str(exc)

        if chat_id:
            database.save_chat_document(
                chat_id=chat_id,
                filename=existing_contract["filename"],
                file_path=str(pdf_path),
                vectorstore_path=namespace or "",
            )

        return {
            "document_id": existing_contract["id"],
            "filename": existing_contract["filename"],
            "file_path": str(pdf_path),
            "vectorstore_path": namespace,
            "chunks_count": 0,
            "duplicate": True,
            "extraction_error": extraction_error,
        }

    # --------------------------------------
    # 3. Save PDF locally
    # --------------------------------------

    contract_directory = Path("contract_library") / "contracts" / file_hash
    contract_directory.mkdir(parents=True, exist_ok=True)
    pdf_path = contract_directory / filename

    with open(pdf_path, "wb") as file:
        file.write(pdf_bytes)

    # --------------------------------------
    # 4. Register in Neon (vectorstore_path = Pinecone namespace = file_hash)
    # --------------------------------------

    contract_id, created = database.save_contract(
        filename=filename,
        file_path=str(pdf_path),
        vectorstore_path=file_hash,   # Pinecone namespace
        file_hash=file_hash,
        status="processing",
    )

    if not created:
        existing_contract = database.get_contract(contract_id)
        if existing_contract and existing_contract["status"] == "ready":
            return {
                "document_id": contract_id,
                "filename": existing_contract["filename"],
                "file_path": existing_contract["file_path"],
                "vectorstore_path": existing_contract.get("vectorstore_path") or file_hash,
                "chunks_count": 0,
                "duplicate": True,
                "extraction_error": None,
            }
        raise RuntimeError(
            "This PDF is already registered in the library but is not ready."
        )

    # --------------------------------------
    # 5. Split, embed, upsert to Pinecone
    # --------------------------------------

    try:
        chunks = load_and_split_pdf(str(pdf_path))

        if not chunks:
            raise ValueError("No readable text found in the uploaded PDF.")

        create_vector_store(chunks, collection_name=file_hash)

        extraction_error = None
        try:
            extracted_details = extract_contract_details(str(pdf_path))
            database.save_extracted_contract_details(contract_id, extracted_details)
        except Exception as exc:
            extraction_error = str(exc)

        database.update_contract_status(contract_id, "ready")

    except Exception:
        database.update_contract_status(contract_id, "failed")
        raise

    # --------------------------------------
    # 6. Legacy chat association
    # --------------------------------------

    if chat_id:
        database.save_chat_document(
            chat_id=chat_id,
            filename=filename,
            file_path=str(pdf_path),
            vectorstore_path=file_hash,
        )

    return {
        "document_id": contract_id,
        "filename": filename,
        "file_path": str(pdf_path),
        "vectorstore_path": file_hash,
        "chunks_count": len(chunks),
        "duplicate": False,
        "extraction_error": extraction_error,
    }