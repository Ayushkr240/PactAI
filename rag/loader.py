
"""
loader.py

Responsibilities:
1. Load PDF documents.
2. Split documents into chunks for RAG.

This module does NOT:
- Generate embeddings
- Create vector stores
- Retrieve documents
- Interact with the LLM
"""

from pathlib import Path

from langchain_community.document_loaders import PyPDFLoader
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter


# ==========================================================
# CONFIGURATION
# ==========================================================

CHUNK_SIZE = 1200
CHUNK_OVERLAP = 250


# ==========================================================
# PDF LOADER
# ==========================================================

def load_pdf(pdf_path: str) -> list[Document]:
    """
    Load a PDF and return its pages as LangChain Documents.

    Each Document contains:
    - Page text
    - Source metadata
    - Page number metadata
    """

    pdf_file = Path(pdf_path)

    if not pdf_file.exists():
        raise FileNotFoundError(f"PDF not found: {pdf_file}")

    if pdf_file.suffix.lower() != ".pdf":
        raise ValueError("Only PDF files are supported.")

    loader = PyPDFLoader(str(pdf_file))

    documents = loader.load()

    if not documents:
        raise ValueError("No text could be extracted from the PDF.")

    return documents


# ==========================================================
# DOCUMENT SPLITTER
# ==========================================================

def split_documents(
    documents: list[Document],
) -> list[Document]:
    """
    Split documents into smaller overlapping chunks.

    Original page metadata is preserved in the chunks.
    """

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=CHUNK_SIZE,
        chunk_overlap=CHUNK_OVERLAP,
        length_function=len,
        is_separator_regex=False,
    )

    chunks = splitter.split_documents(documents)

    return chunks


# ==========================================================
# COMBINED UTILITY
# ==========================================================

def load_and_split_pdf(pdf_path: str) -> list[Document]:
    """
    Load a PDF and return its chunked documents.
    """

    documents = load_pdf(pdf_path)

    chunks = split_documents(documents)

    return chunks
