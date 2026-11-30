
from typing import TypedDict

from langgraph.graph import StateGraph, START, END
from langgraph.graph.message import MessagesState

from langchain_core.messages import HumanMessage, AIMessage, SystemMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_groq import ChatGroq
from dotenv import load_dotenv

load_dotenv()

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

    # Handle Gemini's list-based response format
    if isinstance(title, list):
        title = "".join(
            block.get("text", "")
            for block in title
            if isinstance(block, dict) and block.get("type") == "text"
        )

    return title.strip()

# ==========================================
# 3. DEFINE CHATBOT NODE
# ==========================================

def chatbot(state: MessagesState):
    """Generate an AI response using the conversation history."""

    messages = [
        *state["messages"]
    ]

    response = llm.invoke(messages)

    return {
        "messages": [response]
    }


# ==========================================
# 4. BUILD LANGGRAPH
# ==========================================

def build_graph():
    """Build and compile the chatbot graph."""

    graph = StateGraph(MessagesState)

    # Add chatbot node
    graph.add_node("chatbot", chatbot)

    # Define workflow
    graph.add_edge(START, "chatbot")
    graph.add_edge("chatbot", END)

    # Compile graph
    return graph.compile()


# ==========================================
# 5. COMPILE GRAPH
# ==========================================

chatbot_graph = build_graph()


# ==========================================
# 6. RESPONSE FUNCTION
# ==========================================

def get_response(chat_history):
    """
    Accept conversation history, invoke LangGraph,
    and return the latest AI response.
    """

    messages = []

    for message in chat_history:

        if message["role"] == "user":
            messages.append(
                HumanMessage(content=message["content"])
            )

        elif message["role"] == "assistant":
            messages.append(
                AIMessage(content=message["content"])
            )

    # Invoke LangGraph
    result = chatbot_graph.invoke({
        "messages": messages
    })

    # Extract latest AI message
    response = result["messages"][-1]

    return response.content
