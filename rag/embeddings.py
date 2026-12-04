
"""
embeddings.py

Responsibilities:
1. Generate embeddings for document chunks.
2. Create a FAISS vector store.
3. Save the vector store locally.
4. Load an existing vector store.

This module does NOT:
- Load PDFs
- Split documents
- Retrieve relevant chunks
- Interact with the chatbot
"""

from pathlib import Path

from langchain_google_genai import GoogleGenerativeAIEmbeddings
from langchain_community.vectorstores import FAISS


# ==========================================================
# CONFIGURATION
# ==========================================================

EMBEDDING_MODEL = "models/gemini-embedding-001"

VECTORSTORE_DIR = Path("vectorstores")


# ==========================================================
# EMBEDDING MODEL
# ==========================================================

def get_embeddings():
    """
    Initialize and return the Gemini embedding model.
    """

    embeddings = GoogleGenerativeAIEmbeddings(
        model=EMBEDDING_MODEL
    )

    return embeddings


# ==========================================================
# CREATE VECTOR STORE
# ==========================================================

def create_vector_store(chunks, save_path: str = None):
    """
    Convert document chunks into embeddings
    and create a FAISS vector store.

    Args:
        chunks: List of LangChain Document objects.
        save_path: Directory where vector store will be saved.

    Returns:
        FAISS vector store.
    """

    if not chunks:
        raise ValueError("No document chunks provided.")

    embeddings = get_embeddings()

    vector_store = FAISS.from_documents(
        documents=chunks,
        embedding=embeddings
    )

    if save_path is None:
        save_path = VECTORSTORE_DIR

    save_vector_store(vector_store, save_path)

    return vector_store


# ==========================================================
# SAVE VECTOR STORE
# ==========================================================

def save_vector_store(vector_store, save_path):
    """
    Save the FAISS vector store locally.
    """

    save_path = Path(save_path)

    save_path.mkdir(parents=True, exist_ok=True)

    vector_store.save_local(str(save_path))

    print(f"Vector store saved at: {save_path}")


# ==========================================================
# LOAD VECTOR STORE
# ==========================================================

def load_vector_store(save_path):
    """
    Load an existing FAISS vector store from disk.
    """

    save_path = Path(save_path)

    if not save_path.exists():
        raise FileNotFoundError(
            f"Vector store not found at: {save_path}"
        )

    embeddings = get_embeddings()

    vector_store = FAISS.load_local(
        folder_path=str(save_path),
        embeddings=embeddings,
        allow_dangerous_deserialization=True
    )

    return vector_store
