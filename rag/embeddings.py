"""
embeddings.py — Pinecone-backed vector store for PactAI.

Each contract gets its own Pinecone namespace (the contract's file_hash),
so retrieval can still search per-contract indexes just like the old
per-contract FAISS directories.
"""

import os
from dotenv import load_dotenv

from pinecone import Pinecone, ServerlessSpec
from langchain_google_genai import GoogleGenerativeAIEmbeddings
from langchain_pinecone import PineconeVectorStore

load_dotenv()


# ==========================================================
# CONFIGURATION
# ==========================================================

EMBEDDING_MODEL = "models/gemini-embedding-001"

INDEX_NAME = "pactai-contracts"
EMBEDDING_DIM = 768
PINECONE_REGION = "us-east-1"


# ==========================================================
# EMBEDDING MODEL
# ==========================================================

def get_embeddings():
    """Initialize and return the Gemini embedding model with 768 dimensions."""
    return GoogleGenerativeAIEmbeddings(
        model=EMBEDDING_MODEL,
        output_dimensionality=768,
    )


# ==========================================================
# PINECONE CLIENT / INDEX
# ==========================================================

def get_pinecone_client():
    return Pinecone(api_key=os.environ["PINECONE_API_KEY"])


def ensure_index_exists():
    """Return the Pinecone Index, creating it if missing."""
    pc = get_pinecone_client()
    existing = [i.name for i in pc.list_indexes()]
    if INDEX_NAME not in existing:
        pc.create_index(
            name=INDEX_NAME,
            dimension=EMBEDDING_DIM,
            metric="cosine",
            spec=ServerlessSpec(cloud="aws", region=PINECONE_REGION),
        )
        print(f"[Pinecone] Created index '{INDEX_NAME}'.")
    return pc.Index(INDEX_NAME)


# ==========================================================
# CREATE / UPSERT VECTOR STORE
# ==========================================================

def create_vector_store(chunks, save_path: str = None, collection_name: str = None):
    """
    Upsert chunks into a Pinecone namespace.

    Args:
        chunks: List of LangChain Document objects.
        save_path: Ignored (kept for signature compatibility).
        collection_name: Namespace to use (usually the contract's file_hash).
                         Defaults to "default" if None.

    Returns:
        PineconeVectorStore bound to the namespace.
    """
    if not chunks:
        raise ValueError("No document chunks provided.")

    index = ensure_index_exists()
    embeddings = get_embeddings()
    namespace = collection_name or "default"

    vector_store = PineconeVectorStore(
        index=index,
        embedding=embeddings,
        namespace=namespace,
    )
    vector_store.add_documents(chunks)
    print(f"[Pinecone] Upserted {len(chunks)} chunks into namespace '{namespace}'.")
    return vector_store


# ==========================================================
# LOAD VECTOR STORE
# ==========================================================

def load_vector_store(collection_name: str):
    """
    Return a PineconeVectorStore bound to a namespace.

    Args:
        collection_name: Namespace (contract's file_hash).
    """
    if not collection_name:
        raise ValueError("collection_name (namespace) is required.")

    index = ensure_index_exists()
    embeddings = get_embeddings()

    return PineconeVectorStore(
        index=index,
        embedding=embeddings,
        namespace=collection_name,
    )