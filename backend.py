
from langgraph.graph import StateGraph, START, END
from langgraph.graph.message import MessagesState

from langchain_core.messages import HumanMessage, AIMessage, SystemMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_groq import ChatGroq
from dotenv import load_dotenv

from pathlib import Path

from database import get_chat_document
from rag.retriever import get_vector_store, retrieve_documents
from rag.prompts import build_prompt

load_dotenv()


# ==========================================
# 1. DEFINE CHAT STATE
# ==========================================

class ChatState(MessagesState):
    chat_id: str | None


# ==========================================
# 2. INITIALIZE LLM
# ==========================================

llm = ChatGoogleGenerativeAI(
    model="gemini-3.1-flash-lite",
    temperature=0.7
)

title_llm = ChatGroq(
    model="openai/gpt-oss-120b",
    temperature=0
)


# ==========================================
# 3. GENERATE CHAT TITLE
# ==========================================

def generate_chat_title(user_message):

    prompt = f"""
Generate a short title for a conversation based on the user's first message.

Rules:
- The title must contain only 2 or 3 words.
- Capture the main topic of the message.
- Make the title clear, natural, and meaningful.
- Do not use quotation marks.
- Do not include explanations.
- Return only the title.

User message: {user_message}
"""

    response = title_llm.invoke(prompt)

    title = response.content

    # Handle list-based response formats
    if isinstance(title, list):

        title = "".join(
            block.get("text", "")
            for block in title
            if isinstance(block, dict) and block.get("type") == "text"
        )

    return title.strip()


# ==========================================
# 4. FORMAT RETRIEVED DOCUMENTS
# ==========================================

def format_documents(documents):

    if not documents:
        return "No relevant document context was retrieved."

    formatted_chunks = []

    for doc in documents:

        source = doc.metadata.get("source", "Unknown source")

        # Display only the filename instead of the complete path
        source_name = Path(source).name if source else "Unknown source"

        page = doc.metadata.get(
            "page_label",
            doc.metadata.get("page", "Unknown")
        )

        chunk_text = doc.page_content

        formatted_chunk = f"""
Source: {source_name}
Page: {page}

Content:
{chunk_text}
"""

        formatted_chunks.append(formatted_chunk.strip())

    return "\n\n------------------------------\n\n".join(
        formatted_chunks
    )


# ==========================================
# 5. DEFINE CHATBOT NODE
# ==========================================

def chatbot(state: ChatState):

    """Generate a response using normal chat or contract RAG."""

    messages = state["messages"]
    chat_id = state.get("chat_id")

    # ==========================================
    # NORMAL CHAT MODE
    # ==========================================

    if not chat_id:

        response = llm.invoke(messages)

        return {
            "messages": [response]
        }

    # ==========================================
    # CHECK CHAT DOCUMENT ASSOCIATION
    # ==========================================

    chat_document = get_chat_document(chat_id)

    # If the chat has no uploaded document,
    # continue with normal chat.
    if not chat_document:

        response = llm.invoke(messages)

        return {
            "messages": [response]
        }

    vectorstore_path = chat_document.get("vectorstore_path")

    # If no vectorstore path exists, fallback to normal chat
    if not vectorstore_path:

        response = llm.invoke(messages)

        return {
            "messages": [response]
        }

    # ==========================================
    # CONTRACT RAG MODE
    # ==========================================

    # Get the latest user question
    question = messages[-1].content

    # Load the FAISS vector store belonging to this chat
    vector_store = get_vector_store(vectorstore_path)

    # Retrieve relevant chunks
    documents = retrieve_documents(
        query=question,
        vector_store=vector_store,
        k=4
    )

    # ==========================================
    # BUILD CHAT HISTORY FOR PROMPT
    # ==========================================

    history = []

    for message in messages[:-1]:
        if isinstance(message, HumanMessage):
            history.append({
                "role": "user",
                "content": message.content
            })

        elif isinstance(message, AIMessage):
            history.append({
                "role": "assistant",
                "content": message.content
            })

    # ==========================================
    # BUILD RAG PROMPT
    # ==========================================

    prompt = build_prompt(
        question=question,
        documents=documents,
        history=history
    )
        

    # ==========================================
    # GENERATE RESPONSE
    # ==========================================

    response = llm.invoke([
        HumanMessage(content=prompt)
    ])

    return {
        "messages": [response]
    }


# ==========================================
# 6. BUILD LANGGRAPH
# ==========================================

def build_graph():

    """Build and compile the chatbot graph."""

    graph = StateGraph(ChatState)

    # Add chatbot node
    graph.add_node("chatbot", chatbot)

    # Define workflow
    graph.add_edge(START, "chatbot")
    graph.add_edge("chatbot", END)

    # Compile graph
    return graph.compile()


# ==========================================
# 7. COMPILE GRAPH
# ==========================================

chatbot_graph = build_graph()


# ==========================================
# 8. RESPONSE FUNCTION
# ==========================================

def get_response(chat_history, chat_id=None):

    """
    Accept conversation history and an optional chat ID,
    invoke LangGraph, and return the latest AI response.
    """

    messages = []

    # Convert chat history into LangChain messages
    for message in chat_history:

        if message["role"] == "user":

            messages.append(
                HumanMessage(content=message["content"])
            )

        elif message["role"] == "assistant":

            messages.append(
                AIMessage(content=message["content"])
            )

    # ==========================================
    # INVOKE LANGGRAPH
    # ==========================================

    result = chatbot_graph.invoke({
        "messages": messages,
        "chat_id": chat_id
    })

    # ==========================================
    # EXTRACT LATEST AI MESSAGE
    # ==========================================

    response = result["messages"][-1]

    return response.content
