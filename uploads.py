"""
uploads.py

Central PDF upload pipeline shared by the Streamlit frontend (during
migration) and the FastAPI backend.

Responsibilities:
- Validate the incoming PDF bytes and filename.
- SHA-256 hash + duplicate check against the central contract library.
- Save the PDF under contract_library/contracts/<hash>/.
- Split, embed, and create the FAISS index under
  contract_library/vectorstores/<hash>/.
- Extract structured dates / payment milestones via Gemini.
- Update SQLite contract status.
- Maintain the legacy chat_documents association when chat_id is supplied.

The function takes plain data (filename, bytes, optional chat_id) so both
Streamlit and FastAPI callers can adapt to it without sharing a framework
object.
"""

import hashlib
from pathlib import Path

import database
from backend import extract_contract_details
from rag.loader import load_and_split_pdf
from rag.embeddings import create_vector_store


def process_uploaded_pdf(filename: str, pdf_bytes: bytes, chat_id: str | None = None) -> dict:
    """
    Store a PDF in the central contract library, create its FAISS index
    only when it is a new contract, and temporarily maintain the legacy
    chat_documents association for compatibility with the current backend.

    Args:
        filename: Original filename (basename). Only the basename is used.
        pdf_bytes: Raw PDF file bytes.
        chat_id: Optional active chat ID for the legacy chat_documents link.

    Returns:
        dict with document_id, filename, file_path, vectorstore_path,
        chunks_count, duplicate, extraction_error.
    """

    # --------------------------------------
    # 1. Validate input and calculate SHA-256
    # --------------------------------------

    if not pdf_bytes:
        raise ValueError("The uploaded PDF is empty.")

    file_hash = hashlib.sha256(pdf_bytes).hexdigest()

    # Use only the filename, not any path supplied by the upload.
    filename = Path(filename).name

    if not filename.lower().endswith(".pdf"):
        raise ValueError("Only PDF files are supported.")

    # --------------------------------------
    # 2. Check whether this PDF is already
    #    present in the central library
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
        vectorstore_directory = Path(existing_contract["vectorstore_path"])

        if not pdf_path.is_file():
            raise FileNotFoundError(
                f"The existing library PDF is missing: {pdf_path}"
            )

        if not vectorstore_directory.is_dir():
            raise FileNotFoundError(
                "The existing FAISS index is missing: "
                f"{vectorstore_directory}"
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

        # Temporary compatibility: the current backend still expects
        # a document association for the active chat.
        if chat_id:
            database.save_chat_document(
                chat_id=chat_id,
                filename=existing_contract["filename"],
                file_path=str(pdf_path),
                vectorstore_path=str(vectorstore_directory)
            )

        return {
            "document_id": existing_contract["id"],
            "filename": existing_contract["filename"],
            "file_path": str(pdf_path),
            "vectorstore_path": str(vectorstore_directory),
            "chunks_count": 0,
            "duplicate": True,
            "extraction_error": extraction_error
        }

    # --------------------------------------
    # 3. Define central library paths
    # --------------------------------------

    contract_directory = (
        Path("contract_library") / "contracts" / file_hash
    )

    vectorstore_directory = (
        Path("contract_library") / "vectorstores" / file_hash
    )

    contract_directory.mkdir(parents=True, exist_ok=True)
    pdf_path = contract_directory / filename

    # --------------------------------------
    # 4. Save the original PDF centrally
    # --------------------------------------

    with open(pdf_path, "wb") as file:
        file.write(pdf_bytes)

    # --------------------------------------
    # 5. Register the contract in SQLite
    # --------------------------------------

    contract_id, created = database.save_contract(
        filename=filename,
        file_path=str(pdf_path),
        vectorstore_path=str(vectorstore_directory),
        file_hash=file_hash,
        status="processing"
    )

    if not created:
        # Protect against another upload registering the same hash
        # between the initial lookup and the database insert.
        existing_contract = database.get_contract(contract_id)

        if existing_contract and existing_contract["status"] == "ready":
            pdf_path = Path(existing_contract["file_path"])
            vectorstore_directory = Path(
                existing_contract["vectorstore_path"]
            )

            if chat_id:
                database.save_chat_document(
                    chat_id=chat_id,
                    filename=existing_contract["filename"],
                    file_path=str(pdf_path),
                    vectorstore_path=str(vectorstore_directory)
                )

            return {
                "document_id": contract_id,
                "filename": existing_contract["filename"],
                "file_path": str(pdf_path),
                "vectorstore_path": str(vectorstore_directory),
                "chunks_count": 0,
                "duplicate": True
            }

        raise RuntimeError(
            "This PDF is already registered in the library but is not ready."
        )

    # --------------------------------------
    # 6. Extract, split and index the PDF
    # --------------------------------------

    try:
        chunks = load_and_split_pdf(str(pdf_path))

        if not chunks:
            raise ValueError(
                "No readable text found in the uploaded PDF."
            )

        create_vector_store(
            chunks,
            save_path=str(vectorstore_directory)
        )

        extraction_error = None
        try:
            # Extract structured dates and payment milestones with Gemini.
            # Persist only the values returned from the contract text.
            extracted_details = extract_contract_details(str(pdf_path))
            database.save_extracted_contract_details(contract_id, extracted_details)
        except Exception as exc:
            # Metadata extraction is separate from RAG indexing. A Gemini
            # failure must not make a successfully indexed contract unusable.
            extraction_error = str(exc)

        # The contract is ready once its FAISS index has been saved.
        database.update_contract_status(contract_id, "ready")

    except Exception:
        database.update_contract_status(contract_id, "failed")
        raise

    # --------------------------------------
    # 7. Temporary legacy association
    # --------------------------------------

    # The current backend still calls get_chat_document(chat_id).
    # Keep this association until global retrieval is implemented.
    if chat_id:
        database.save_chat_document(
            chat_id=chat_id,
            filename=filename,
            file_path=str(pdf_path),
            vectorstore_path=str(vectorstore_directory)
        )

    # --------------------------------------
    # 8. Return processing details
    # --------------------------------------

    return {
        "document_id": contract_id,
        "filename": filename,
        "file_path": str(pdf_path),
        "vectorstore_path": str(vectorstore_directory),
        "chunks_count": len(chunks),
        "duplicate": False,
        "extraction_error": extraction_error
    }