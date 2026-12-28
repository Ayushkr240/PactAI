"""
retriever.py

Responsibilities:
1. Load a Pinecone vector store namespace.
2. Retrieve relevant chunks from one namespace or the entire Contract Library.
3. Rank cross-contract results using relevance scores from the same embedding model.
4. Apply an absolute similarity score threshold when requested.

This module does NOT:
- Load PDFs
- Split documents
- Generate or save embeddings
- Interact with the LLM
"""

from rag.embeddings import load_vector_store
from database import get_all_contracts


# ==========================================================
# CONFIGURATION
# ==========================================================

DEFAULT_TOP_K = 4
DEFAULT_PER_CONTRACT_K = 4
DEFAULT_GLOBAL_TOP_K = 12

# Absolute relevance-score cutoff.
# Pinecone cosine similarity (0-1, higher = better).
# Calibrated 29 Dec 2026: relevant ~0.82, irrelevant ~0.76.
SIMILARITY_SCORE_THRESHOLD = 0.78


# ==========================================================
# LOAD VECTOR STORE
# ==========================================================

def get_vector_store_for_contract(contract):
    """Load the Pinecone vector store namespace for a contract record."""
    namespace = contract.get("vectorstore_path") or contract.get("file_hash")
    if not namespace:
        raise ValueError(
            f"Contract {contract.get('filename') or contract.get('id')} "
            "has no Pinecone namespace (vectorstore_path / file_hash)."
        )
    return load_vector_store(namespace)


def get_vector_store(namespace: str):
    """Load a Pinecone vector store by namespace."""
    if not namespace:
        raise ValueError("Namespace cannot be empty.")
    return load_vector_store(namespace)


# ==========================================================
# RETRIEVE FROM ONE VECTOR STORE
# ==========================================================

def retrieve_documents(
    query: str,
    vector_store=None,
    k: int = DEFAULT_TOP_K,
):
    """Retrieve the most relevant chunks from one vector store."""
    if not query or not query.strip():
        raise ValueError("Query cannot be empty.")

    if k <= 0:
        raise ValueError("k must be greater than zero.")

    if vector_store is None:
        raise ValueError("vector_store is required.")

    return vector_store.similarity_search(query=query, k=k)


def retrieve_with_scores(
    query: str,
    vector_store=None,
    k: int = DEFAULT_TOP_K,
):
    """Retrieve chunks and their relevance scores from one vector store."""
    if not query or not query.strip():
        raise ValueError("Query cannot be empty.")

    if k <= 0:
        raise ValueError("k must be greater than zero.")

    if vector_store is None:
        raise ValueError("vector_store is required.")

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
    Search every selected contract's Pinecone namespace and return the
    globally best chunks.

    Each contract is searched independently via its own namespace.
    Relevance scores (cosine similarity) are used for ranking.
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
        namespace = contract.get("vectorstore_path") or contract.get("file_hash")
        filename = contract.get("filename") or "Unknown contract"
        contract_id = contract.get("id")

        if not namespace:
            failed_indexes.append(f"{filename}: missing Pinecone namespace")
            continue

        try:
            vector_store = get_vector_store(namespace)

            results = vector_store.similarity_search_with_relevance_scores(
                query=query,
                k=k_per_contract,
            )

            for document, score in results:
                score_value = float(score)

                # Apply absolute threshold before ranking.
                if score_threshold is not None and score_value < score_threshold:
                    continue

                document.metadata = dict(document.metadata or {})
                document.metadata["contract_id"] = contract_id
                document.metadata["contract_filename"] = filename
                document.metadata["retrieval_score"] = score_value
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