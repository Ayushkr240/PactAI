"""
classifier.py

Responsibilities:
1. Classify the user's query into: general / contract / none.
2. Select which ready contracts are relevant to a contract question.
3. Decide the dynamic per-contract top-K for retrieval.

This module does NOT:
- Retrieve documents
- Build prompts
- Generate final answers
"""

from typing import Literal

from pydantic import BaseModel, Field
from langchain_groq import ChatGroq
from langchain_google_genai import ChatGoogleGenerativeAI
from dotenv import load_dotenv

load_dotenv()


# ==========================================================
# CONFIGURATION
# ==========================================================

CLASSIFIER_GROQ_MODEL = "openai/gpt-oss-120b"
SELECTOR_GEMINI_MODEL = "gemini-3.1-flash-lite"
TOPK_GEMINI_MODEL = "gemini-3.1-flash-lite"

MIN_K_PER_CONTRACT = 2
MAX_K_PER_CONTRACT = 5
DEFAULT_K_PER_CONTRACT = 3


# ==========================================================
# MODELS
# ==========================================================

class QueryClassification(BaseModel):
    """Structured output for the query classifier."""

    query_type: Literal["general", "contract", "none"] = Field(
        description=(
            "'contract' if the question is about the user's uploaded contracts "
            "and requires retrieval from them. "
            "'general' if the question is a general knowledge or legal/constitutional "
            "question about contracts or legal terms that does NOT require reading "
            "the uploaded contracts. "
            "'none' if the question is chit-chat or unrelated to contracts and legal terms."
        )
    )


class RelevantContracts(BaseModel):
    """Structured output for contract selection."""

    contract_ids: list[str] = Field(
        default_factory=list,
        description=(
            "IDs of contracts from the provided list that are relevant to the "
            "question. Return an empty list if none are clearly relevant."
        )
    )


class TopKDecision(BaseModel):
    """Structured output for dynamic top-K selection."""

    k_per_contract: int = Field(
        description=(
            f"Number of chunks to retrieve from each selected contract index. "
            f"Must be an integer between {MIN_K_PER_CONTRACT} and {MAX_K_PER_CONTRACT}."
        )
    )


# ==========================================================
# LAZY LLM GETTERS
# ==========================================================

def _get_groq_classifier():
    return ChatGroq(
        model=CLASSIFIER_GROQ_MODEL,
        temperature=0,
    )


def _get_gemini_selector():
    return ChatGoogleGenerativeAI(
        model=SELECTOR_GEMINI_MODEL,
        temperature=0,
    )


def _get_gemini_topk():
    return ChatGoogleGenerativeAI(
        model=TOPK_GEMINI_MODEL,
        temperature=0,
    )


# ==========================================================
# 1. QUERY CLASSIFICATION (Groq, structured output)
# ==========================================================

CLASSIFIER_SYSTEM_PROMPT = """
You classify a user's message for a contract analysis assistant.

Choose exactly ONE category:

- "contract": The message asks about the contents of the user's uploaded
  contracts (clauses, parties, dates, payment terms, obligations, termination,
  confidentiality, liability, etc.), OR clearly expects an answer grounded in
  those contracts. It requires retrieval from the uploaded contracts.

- "general": The message asks a general knowledge, legal, or constitutional
  question about contracts or legal terms (for example, "What is consideration
  in contract law?" or "What does force majeure mean in general?"). It does NOT
  require reading the user's uploaded contracts.

- "none": The message is chit-chat, small talk, or unrelated to contracts and
  legal terms (for example, "Hi", "Tell me a joke", "What's the weather?").
"""


def classify_query(question: str) -> QueryClassification:
    """
    Classify a user question as 'general', 'contract', or 'none'.

    Falls back to 'contract' on any failure, so a contract question is never
    accidentally answered without retrieval.
    """
    if not question or not question.strip():
        return QueryClassification(query_type="none")

    try:
        llm = _get_groq_classifier().with_structured_output(QueryClassification)
        result = llm.invoke([
            ("system", CLASSIFIER_SYSTEM_PROMPT),
            ("human", question),
        ])

        if isinstance(result, QueryClassification):
            return result

        # Some providers return a dict.
        if isinstance(result, dict):
            return QueryClassification(**result)

        return QueryClassification(query_type="contract")

    except Exception as exc:
        print(f"[Classifier fallback] {exc}")
        return QueryClassification(query_type="contract")


# ==========================================================
# 2. RELEVANT CONTRACT SELECTION (Gemini, structured output)
# ==========================================================

SELECTOR_SYSTEM_PROMPT = """
You choose which contracts from the user's Contract Library are relevant
to a question.

You will be given:
- The user's question.
- A list of contracts, each with an ID and a filename.

Return the IDs of contracts whose contents are likely needed to answer the
question. You cannot see the contents, so rely on filenames and the question
wording. If the question plausibly requires all contracts (for example a
comparison across contracts), return all IDs. If no filename clearly matches,
return all IDs rather than an empty list.

Return only IDs that appear in the provided list.
"""


def select_relevant_contracts(question: str, contracts: list[dict]) -> RelevantContracts:
    """
    Ask Gemini which contracts are relevant.

    Falls back to an empty list on failure. The graph treats an empty list
    as "use all ready contracts", preserving the global-library behavior.
    """
    if not contracts:
        return RelevantContracts(contract_ids=[])

    if not question or not question.strip():
        return RelevantContracts(contract_ids=[])

    contract_lines = "\n".join(
        f"- id={c.get('id')} | filename={c.get('filename') or 'Unknown'}"
        for c in contracts
    )

    user_prompt = f"""
Question:
{question.strip()}

Contracts:
{contract_lines}
"""

    try:
        llm = _get_gemini_selector().with_structured_output(RelevantContracts)
        result = llm.invoke([
            ("system", SELECTOR_SYSTEM_PROMPT),
            ("human", user_prompt),
        ])

        if isinstance(result, RelevantContracts):
            parsed = result
        elif isinstance(result, dict):
            parsed = RelevantContracts(**result)
        else:
            return RelevantContracts(contract_ids=[])

        valid_ids = {c.get("id") for c in contracts}
        filtered = [cid for cid in parsed.contract_ids if cid in valid_ids]

        return RelevantContracts(contract_ids=filtered)

    except Exception as exc:
        print(f"[Contract selector fallback] {exc}")
        return RelevantContracts(contract_ids=[])


# ==========================================================
# 3. DYNAMIC TOP-K SELECTION (Gemini, structured output)
# ==========================================================

TOPK_SYSTEM_PROMPT = f"""
You decide how many chunks to retrieve from each selected contract index.

Rules:
- Return an integer k_per_contract between {MIN_K_PER_CONTRACT} and {MAX_K_PER_CONTRACT}.
- Use {MIN_K_PER_CONTRACT} for simple, single-fact questions.
- Use {MAX_K_PER_CONTRACT} for broad, comparative, or multi-part questions.
- Use a middle value for average questions.
- Consider how many contracts are selected: more contracts can justify a
  slightly lower k per contract to keep total context manageable.
"""


def determine_top_k(question: str, contract_count: int) -> TopKDecision:
    """
    Ask Gemini for the per-contract top-K, clamped to the configured range.
    """
    if not question or not question.strip():
        return TopKDecision(k_per_contract=DEFAULT_K_PER_CONTRACT)

    user_prompt = f"""
Question:
{question.strip()}

Number of selected contracts: {contract_count}
"""

    try:
        llm = _get_gemini_topk().with_structured_output(TopKDecision)
        result = llm.invoke([
            ("system", TOPK_SYSTEM_PROMPT),
            ("human", user_prompt),
        ])

        if isinstance(result, TopKDecision):
            parsed = result
        elif isinstance(result, dict):
            parsed = TopKDecision(**result)
        else:
            return TopKDecision(k_per_contract=DEFAULT_K_PER_CONTRACT)

        k = int(parsed.k_per_contract)
        k = max(MIN_K_PER_CONTRACT, min(MAX_K_PER_CONTRACT, k))

        return TopKDecision(k_per_contract=k)

    except Exception as exc:
        print(f"[Top-K fallback] {exc}")
        return TopKDecision(k_per_contract=DEFAULT_K_PER_CONTRACT)