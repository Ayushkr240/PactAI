"""
retriever.py

Responsibilities:
1. Load an existing FAISS vector store.
2. Retrieve relevant chunks from one store or the entire Contract Library.
3. Rank cross-contract results using relevance scores from the same embedding model.
4. Apply an absolute similarity score threshold when requested.

This module does NOT:
- Load PDFs
- Split documents
- Generate or save embeddings
- Interact with the LLM
"""

from pathlib import Path

from rag.embeddings import load_vector_store, VECTORSTORE_DIR
from database import get_all_contracts


# ==========================================================
# CONFIGURATION
# ==========================================================

DEFAULT_VECTORSTORE_PATH = "vectorstores/test_contract"
DEFAULT_TOP_K = 4
DEFAULT_PER_CONTRACT_K = 4
DEFAULT_GLOBAL_TOP_K = 12

# Absolute relevance-score cutoff. LangChain's relevance scores are in [0, 1]
# for FAISS with cosine/normalized embeddings (higher = more relevant).
SIMILARITY_SCORE_THRESHOLD = 0.5


# ==========================================================
# LOAD VECTOR STORE
# ==========================================================

def get_vector_store(vectorstore_path: str = DEFAULT_VECTORSTORE_PATH):
    """Load a saved FAISS vector store."""
    vectorstore_path = Path(vectorstore_path)

    if not vectorstore_path.exists():
        raise FileNotFoundError(
            f"Vector store not found: {vectorstore_path}"
        )

    return load_vector_store(vectorstore_path)


# ==========================================================
# RETRIEVE FROM ONE VECTOR STORE
# ==========================================================

def retrieve_documents(
    query: str,
    vector_store=None,
    k: int = DEFAULT_TOP_K,
):
    """Retrieve the most relevant chunks from one FAISS vector store."""
    if not query or not query.strip():
        raise ValueError("Query cannot be empty.")

    if k <= 0:
        raise ValueError("k must be greater than zero.")

    if vector_store is None:
        vector_store = get_vector_store()

    return vector_store.similarity_search(query=query, k=k)


def retrieve_with_scores(
    query: str,
    vector_store=None,
    k: int = DEFAULT_TOP_K,
):
    """Retrieve chunks and their FAISS relevance scores from one store."""
    if not query or not query.strip():
        raise ValueError("Query cannot be empty.")

    if k <= 0:
        raise ValueError("k must be greater than zero.")

    if vector_store is None:
        vector_store = get_vector_store()

    return vector_store.similarity_search_with_relevance_scores(
        query=query,
        k=k,
    )


# ==========================================================
# GLOBAL CONTRACT LIBRARY RETRIEVAL
# ==========================================================

def retrieve_from_contract_library(
    query: str,
    contracts=None,
    k_per_contract: int = DEFAULT_PER_CONTRACT_K,
    max_total: int = DEFAULT_GLOBAL_TOP_K,
    score_threshold: float | None = None,
):
    """
    Search every selected contract index and return the globally best chunks.

    Each contract is searched independently. Relevance scores are used for
    ranking because every index uses the same Gemini embedding model and
    LangChain relevance-score interface.

    If score_threshold is provided, chunks whose relevance score is below the
    threshold are discarded before ranking and slicing to max_total.

    Returned documents retain their original metadata and additionally
    contain contract_id, contract_filename, and retrieval_score.
    """
    if not query or not query.strip():
        raise ValueError("Query cannot be empty.")

    if k_per_contract <= 0 or max_total <= 0:
        raise ValueError("Retrieval limits must be greater than zero.")

    if contracts is None:
        contracts = get_all_contracts(status="ready")

    if not contracts:
        return []

    ranked_results = []
    failed_indexes = []

    for contract in contracts:
        vectorstore_path = contract.get("vectorstore_path")
        filename = contract.get("filename") or "Unknown contract"
        contract_id = contract.get("id")

        if not vectorstore_path:
            failed_indexes.append(f"{filename}: missing vectorstore path")
            continue

        try:
            vector_store = get_vector_store(vectorstore_path)

            results = vector_store.similarity_search_with_relevance_scores(
                query=query,
                k=k_per_contract,
            )

            for document, score in results:
                score_value = float(score)

                # Apply absolute threshold before ranking.
                if score_threshold is not None and score_value < score_threshold:
                    continue

                # Preserve existing loader metadata (including page/source).
                document.metadata = dict(document.metadata or {})
                document.metadata["contract_id"] = contract_id
                document.metadata["contract_filename"] = filename
                document.metadata["retrieval_score"] = score_value

                # Use the library filename as the authoritative citation name.
                document.metadata["source"] = filename

                ranked_results.append((score_value, document))

        except Exception as exc:
            failed_indexes.append(f"{filename}: {exc}")

    if not ranked_results:
        if failed_indexes:
            details = "; ".join(failed_indexes)
            raise RuntimeError(
                "No contract indexes could be searched. " + details
            )
        return []

    # Higher relevance score means a better match.
    ranked_results.sort(key=lambda item: item[0], reverse=True)

    if failed_indexes:
        print(
            "[Contract Library retrieval warning] Some indexes were skipped: "
            + "; ".join(failed_indexes)
        )

    return [
        document
        for _, document in ranked_results[:max_total]
    ]