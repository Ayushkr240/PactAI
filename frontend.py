import streamlit as st
import database
import uuid
from pathlib import Path

from backend import get_response, generate_chat_title
from rag.loader import load_and_split_pdf
from rag.embeddings import create_vector_store


# ==========================================
# 1. PAGE CONFIGURATION
# ==========================================

st.set_page_config(
    page_title="PactAI",
    page_icon="🔖",
    layout="wide",
    initial_sidebar_state="expanded"
)


# ==========================================
# 2. INITIALIZE DATABASE
# ==========================================

database.init_db()


# ==========================================
# 3. SESSION STATE INITIALIZATION
# ==========================================

if "active_chat_id" not in st.session_state:

    chats = database.get_all_chats()

    if chats:
        st.session_state.active_chat_id = chats[0]["id"]
    else:
        st.session_state.active_chat_id = None


if "rename_chat_id" not in st.session_state:
    st.session_state.rename_chat_id = None


if "confirm_delete_id" not in st.session_state:
    st.session_state.confirm_delete_id = None


if "selected_action_chat" not in st.session_state:
    st.session_state.selected_action_chat = None


# ==========================================
# 4. HELPER FUNCTIONS
# ==========================================

def create_new_chat():

    chat_id = database.create_chat("New Chat")

    st.session_state.active_chat_id = chat_id
    st.session_state.rename_chat_id = None
    st.session_state.confirm_delete_id = None
    st.session_state.selected_action_chat = None

    st.rerun()


def open_chat(chat_id):

    st.session_state.active_chat_id = chat_id
    st.session_state.rename_chat_id = None
    st.session_state.confirm_delete_id = None
    st.session_state.selected_action_chat = None

    st.rerun()


def handle_rename(chat_id, new_title):

    new_title = new_title.strip()

    if new_title:

        database.rename_chat(
            chat_id,
            new_title
        )

    st.session_state.rename_chat_id = None
    st.session_state.selected_action_chat = None

    st.rerun()


def handle_delete(chat_id):

    database.delete_chat(chat_id)

    if st.session_state.active_chat_id == chat_id:
        st.session_state.active_chat_id = None

    st.session_state.rename_chat_id = None
    st.session_state.confirm_delete_id = None
    st.session_state.selected_action_chat = None

    st.rerun()


# Convert Gemini's response into a normal text string
def normalize_response(response):

    # Already a normal string
    if isinstance(response, str):
        return response

    # Gemini may return a list of content blocks
    if isinstance(response, list):

        text_parts = []

        for block in response:

            if isinstance(block, dict):

                if block.get("type") == "text":
                    text_parts.append(block.get("text", ""))

            elif isinstance(block, str):

                text_parts.append(block)

        return "\n".join(text_parts)

    # Fallback for other response types
    return str(response)

def process_uploaded_pdf(uploaded_file, chat_id):
    """
    Process an uploaded PDF, create a unique FAISS vector store,
    and associate it with the current chat.
    """

    # Generate a unique ID for this document
    document_id = str(uuid.uuid4())

    # --------------------------------------
    # 1. Create unique directories
    # --------------------------------------

    pdf_directory = Path("uploaded_pdfs") / chat_id
    vectorstore_directory = Path("vectorstores") / chat_id / document_id

    pdf_directory.mkdir(parents=True, exist_ok=True)
    vectorstore_directory.mkdir(parents=True, exist_ok=True)

    # --------------------------------------
    # 2. Save uploaded PDF
    # --------------------------------------

    pdf_path = pdf_directory / f"{document_id}_{uploaded_file.name}"

    with open(pdf_path, "wb") as file:
        file.write(uploaded_file.getvalue())

    # --------------------------------------
    # 3. Extract and split PDF
    # --------------------------------------

    chunks = load_and_split_pdf(str(pdf_path))

    if not chunks:
        raise ValueError("No readable text found in the uploaded PDF.")

    # --------------------------------------
    # 4. Create FAISS vector store
    # --------------------------------------

    create_vector_store(
        chunks,
        save_path=str(vectorstore_directory)
    )

    # --------------------------------------
    # 5. Save association in SQLite
    # --------------------------------------

    database.save_chat_document(
        chat_id=chat_id,
        filename=uploaded_file.name,
        file_path=str(pdf_path),
        vectorstore_path=str(vectorstore_directory)
    )

    # --------------------------------------
    # 6. Return processing details
    # --------------------------------------

    return {
        "document_id": document_id,
        "filename": uploaded_file.name,
        "file_path": str(pdf_path),
        "vectorstore_path": str(vectorstore_directory),
        "chunks_count": len(chunks)
    }

# ==========================================
# 5. SIDEBAR
# ==========================================

with st.sidebar:

    st.markdown("## 🔖 PactAI")

    # New Chat Button
    if st.button(
        "＋ New Chat",
        use_container_width=True,
        type="primary"
    ):
        create_new_chat()

    st.markdown("---")

    st.markdown("### Your conversations")

    chats = database.get_all_chats()

    if not chats:
        st.caption("No conversations yet.")

    # Display conversations
    for chat in chats:

        chat_id = chat["id"]
        chat_title = chat["title"]

        is_active = chat_id == st.session_state.active_chat_id

        col1, col2 = st.columns([5, 1])

        # Open conversation
        with col1:

            label = f"▸ {chat_title}" if is_active else chat_title

            if st.button(
                label,
                key=f"open_{chat_id}",
                use_container_width=True
            ):
                open_chat(chat_id)

        # Chat actions
        with col2:

            if st.button(
                "⋯",
                key=f"actions_{chat_id}"
            ):

                if st.session_state.selected_action_chat == chat_id:

                    st.session_state.selected_action_chat = None

                else:

                    st.session_state.selected_action_chat = chat_id

                st.rerun()

        # Actions panel
        if st.session_state.selected_action_chat == chat_id:

            with st.container(border=True):

                # Rename
                if st.session_state.rename_chat_id == chat_id:

                    new_title = st.text_input(
                        "Rename conversation",
                        value=chat_title,
                        key=f"rename_input_{chat_id}"
                    )

                    col_save, col_cancel = st.columns(2)

                    with col_save:

                        if st.button(
                            "Save",
                            key=f"save_{chat_id}"
                        ):

                            handle_rename(
                                chat_id,
                                new_title
                            )

                    with col_cancel:

                        if st.button(
                            "Cancel",
                            key=f"cancel_{chat_id}"
                        ):

                            st.session_state.rename_chat_id = None
                            st.session_state.selected_action_chat = None

                            st.rerun()

                else:

                    if st.button(
                        "✏️ Rename",
                        key=f"rename_{chat_id}",
                        use_container_width=True
                    ):

                        st.session_state.rename_chat_id = chat_id
                        st.rerun()

                # Delete
                if st.session_state.confirm_delete_id == chat_id:

                    st.warning("Are you sure you want to delete this chat?")

                    if st.button(
                        "Confirm Delete",
                        key=f"confirm_{chat_id}",
                        type="primary",
                        use_container_width=True
                    ):

                        handle_delete(chat_id)

                    if st.button(
                        "Cancel Delete",
                        key=f"cancel_delete_{chat_id}",
                        use_container_width=True
                    ):

                        st.session_state.confirm_delete_id = None
                        st.session_state.selected_action_chat = None

                        st.rerun()

                else:

                    if st.button(
                        "🗑️ Delete",
                        key=f"delete_{chat_id}",
                        use_container_width=True
                    ):

                        st.session_state.confirm_delete_id = chat_id
                        st.rerun()

    st.markdown("---")

    st.caption("Powered by LangGraph · Gemini · SQLite")


# ==========================================
# 6. MAIN CHAT AREA
# ==========================================

# st.title("r Chat")


# ==========================================
# 7. LOAD ACTIVE CHAT
# ==========================================

active_chat_id = st.session_state.active_chat_id

current_chat = None
chat_messages = []

if active_chat_id:

    current_chat = database.get_chat(active_chat_id)

    chat_messages = database.get_chat_messages(
        active_chat_id
    )


# ==========================================
# 8. DISPLAY CHAT HISTORY
# ==========================================

if chat_messages:

    for message in chat_messages:

        role = message["role"]
        content = message["content"]

        with st.chat_message(role):

            st.markdown(content)


# ==========================================
# 9. CHAT INPUT
# ==========================================

user_input = st.chat_input(
    "Message PactAI...",
    accept_file=True,
    file_type=["pdf"],
    max_upload_size=20,
    key="chat_input"
)

# ==========================================
# 10. PROCESS USER MESSAGE
# ==========================================

if user_input:

    # --------------------------------------
    # 1. Extract text and uploaded file
    # --------------------------------------

    message_text = user_input.text
    uploaded_files = user_input.files

    # --------------------------------------
    # 2. Create a chat if none is active
    # --------------------------------------

    if not st.session_state.active_chat_id:

        active_chat_id = database.create_chat()

        st.session_state.active_chat_id = active_chat_id

    else:

        active_chat_id = st.session_state.active_chat_id

    # --------------------------------------
    # 3. Process uploaded PDF
    # --------------------------------------

    if uploaded_files:

        for uploaded_file in uploaded_files:

            try:

                with st.spinner(f"Processing {uploaded_file.name}..."):

                    result = process_uploaded_pdf(
                        uploaded_file=uploaded_file,
                        chat_id=active_chat_id
                    )

                st.success(
                    f"📄 {result['filename']} processed successfully! "
                    f"{result['chunks_count']} chunks created."
                )

            except Exception as e:

                st.error(
                    f"Failed to process {uploaded_file.name}: {e}"
                )

                st.exception(e)

    # --------------------------------------
    # 4. Process text message
    # --------------------------------------

    if message_text and message_text.strip():

        # Save user message
        database.save_message(
            active_chat_id,
            "user",
            message_text
        )

        # ----------------------------------
        # Generate chat title
        # ----------------------------------

        current_chat = database.get_chat(active_chat_id)

        if current_chat and current_chat["title"] == "New Chat":

            try:

                title = generate_chat_title(message_text)

                database.rename_chat(
                    active_chat_id,
                    title
                )

            except Exception as e:

                st.warning(f"Title generation failed: {e}")

        # ----------------------------------
        # Retrieve conversation history
        # ----------------------------------

        history = database.get_chat_messages(
            active_chat_id
        )

        # ----------------------------------
        # Generate AI response
        # ----------------------------------

        try:

            with st.chat_message("assistant"):

                with st.spinner("PactAI is thinking..."):

                    raw_response = get_response(
                        history,
                        active_chat_id
                    )

                    response = normalize_response(
                        raw_response
                    )

                # Save AI response
                database.save_message(
                    active_chat_id,
                    "assistant",
                    response
                )

                # Display response
                st.markdown(response)

            st.rerun()

        except Exception as e:

            st.error(f"Response generation failed: {e}")

            st.exception(e)