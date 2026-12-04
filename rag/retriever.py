
"""
retriever.py

Responsibilities:
1. Load an existing FAISS vector store.
2. Retrieve relevant document chunks for a query.
3. Optionally return similarity scores.

This module does NOT:
- Load PDFs
- Split documents
- Generate or save embeddings
- Interact with the LLM
"""

from pathlib import Path

from langchain_community.vectorstores import FAISS

from rag.embeddings import load_vector_store, VECTORSTORE_DIR


# ==========================================================
# CONFIGURATION
# ==========================================================

DEFAULT_VECTORSTORE_PATH = "vectorstores/test_contract"
DEFAULT_TOP_K = 4


# ==========================================================
# LOAD VECTOR STORE
# ==========================================================

def get_vector_store(
    vectorstore_path: str = DEFAULT_VECTORSTORE_PATH,
):
    """
    Load the saved FAISS vector store.
    """

    vectorstore_path = Path(vectorstore_path)

    if not vectorstore_path.exists():
        raise FileNotFoundError(
            f"Vector store not found: {vectorstore_path}"
        )

    return load_vector_store(vectorstore_path)


# ==========================================================
# RETRIEVE DOCUMENTS
# ==========================================================

def retrieve_documents(
    query: str,
    vector_store=None,
    k: int = DEFAULT_TOP_K,
):
    """
    Retrieve the most relevant document chunks for a query.

    Args:
        query: User's question.
        vector_store: Existing FAISS vector store.
        k: Number of chunks to retrieve.

    Returns:
        List of relevant LangChain Document objects.
    """

    if not query or not query.strip():
        raise ValueError("Query cannot be empty.")

    if k <= 0:
        raise ValueError("k must be greater than zero.")

    if vector_store is None:
        vector_store = get_vector_store()

    documents = vector_store.similarity_search(
        query=query,
        k=k,
    )

    return documents


# ==========================================================
# RETRIEVE DOCUMENTS WITH SCORES
# ==========================================================

def retrieve_with_scores(
    query: str,
    vector_store=None,
    k: int = DEFAULT_TOP_K,
):
    """
    Retrieve relevant document chunks along with similarity scores.

    Returns:
        List of tuples: (Document, score)
    """

    if not query or not query.strip():
        raise ValueError("Query cannot be empty.")

    if k <= 0:
        raise ValueError("k must be greater than zero.")

    if vector_store is None:
        vector_store = get_vector_store()

    results = vector_store.similarity_search_with_score(
        query=query,
        k=k,
    )

    return results
