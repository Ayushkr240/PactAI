import streamlit as st
import database
import uuid
import hashlib
from pathlib import Path
from datetime import date
from backend import get_response, generate_chat_title, extract_contract_details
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

def process_uploaded_pdf(uploaded_file, chat_id=None):
    """
    Store a PDF in the central contract library, create its FAISS index
    only when it is a new contract, and temporarily maintain the legacy
    chat_documents association for compatibility with the current backend.
    """

    # --------------------------------------
    # 1. Read PDF bytes and calculate SHA-256
    # --------------------------------------

    pdf_bytes = uploaded_file.getvalue()

    if not pdf_bytes:
        raise ValueError("The uploaded PDF is empty.")

    file_hash = hashlib.sha256(pdf_bytes).hexdigest()

    # Use only the filename, not any path supplied by the upload.
    filename = Path(uploaded_file.name).name

    if not filename.lower().endswith(".pdf"):
        raise ValueError("Only PDF files are supported.")

    # --------------------------------------
    # 2. Check whether this PDF is already
    #    present in the central library
    # --------------------------------------

    existing_contract = database.get_contract_by_hash(file_hash)

    if existing_contract:
        if existing_contract["status"] != "ready":
            raise RuntimeError(
                "This PDF already exists in the contract library, "
                f"but its status is '{existing_contract['status']}'. "
                "Please resolve that contract's processing status before "
                "uploading it again."
            )

        pdf_path = Path(existing_contract["file_path"])
        vectorstore_directory = Path(existing_contract["vectorstore_path"])

        if not pdf_path.is_file():
            raise FileNotFoundError(
                f"The existing library PDF is missing: {pdf_path}"
            )

        if not vectorstore_directory.is_dir():
            raise FileNotFoundError(
                "The existing FAISS index is missing: "
                f"{vectorstore_directory}"
            )

        extraction_error = None
        existing_payments = database.get_contract_payments(existing_contract["id"])
        if (
            not existing_contract.get("renewal_date")
            and not existing_contract.get("contract_end_date")
            and not existing_payments
        ):
            try:
                extracted_details = extract_contract_details(str(pdf_path))
                database.save_extracted_contract_details(
                    existing_contract["id"], extracted_details
                )
            except Exception as exc:
                extraction_error = str(exc)

        # Temporary compatibility: the current backend still expects
        # a document association for the active chat.
        if chat_id:
            database.save_chat_document(
                    chat_id=chat_id,
                    filename=existing_contract["filename"],
                    file_path=str(pdf_path),
                    vectorstore_path=str(vectorstore_directory)
                )

        return {
            "document_id": existing_contract["id"],
            "filename": existing_contract["filename"],
            "file_path": str(pdf_path),
            "vectorstore_path": str(vectorstore_directory),
            "chunks_count": 0,
            "duplicate": True,
            "extraction_error": extraction_error
        }

    # --------------------------------------
    # 3. Define central library paths
    # --------------------------------------

    contract_directory = (
        Path("contract_library") / "contracts" / file_hash
    )

    vectorstore_directory = (
        Path("contract_library") / "vectorstores" / file_hash
    )

    contract_directory.mkdir(parents=True, exist_ok=True)
    pdf_path = contract_directory / filename

    # --------------------------------------
    # 4. Save the original PDF centrally
    # --------------------------------------

    with open(pdf_path, "wb") as file:
        file.write(pdf_bytes)

    # --------------------------------------
    # 5. Register the contract in SQLite
    # --------------------------------------

    contract_id, created = database.save_contract(
        filename=filename,
        file_path=str(pdf_path),
        vectorstore_path=str(vectorstore_directory),
        file_hash=file_hash,
        status="processing"
    )

    if not created:
        # Protect against another upload registering the same hash
        # between the initial lookup and the database insert.
        existing_contract = database.get_contract(contract_id)

        if existing_contract and existing_contract["status"] == "ready":
            pdf_path = Path(existing_contract["file_path"])
            vectorstore_directory = Path(
                existing_contract["vectorstore_path"]
            )

            if chat_id:
                database.save_chat_document(
                    chat_id=chat_id,
                    filename=existing_contract["filename"],
                    file_path=str(pdf_path),
                    vectorstore_path=str(vectorstore_directory)
                )

            return {
                "document_id": contract_id,
                "filename": existing_contract["filename"],
                "file_path": str(pdf_path),
                "vectorstore_path": str(vectorstore_directory),
                "chunks_count": 0,
                "duplicate": True
            }

        raise RuntimeError(
            "This PDF is already registered in the library but is not ready."
        )

    # --------------------------------------
    # 6. Extract, split and index the PDF
    # --------------------------------------

    try:
        chunks = load_and_split_pdf(str(pdf_path))

        if not chunks:
            raise ValueError(
                "No readable text found in the uploaded PDF."
            )

        create_vector_store(
            chunks,
            save_path=str(vectorstore_directory)
        )

        extraction_error = None
        try:
            # Extract structured dates and payment milestones with Gemini.
            # Persist only the values returned from the contract text.
            extracted_details = extract_contract_details(str(pdf_path))
            database.save_extracted_contract_details(contract_id, extracted_details)
        except Exception as exc:
            # Metadata extraction is separate from RAG indexing. A Gemini
            # failure must not make a successfully indexed contract unusable.
            extraction_error = str(exc)

        # The contract is ready once its FAISS index has been saved.
        database.update_contract_status(contract_id, "ready")

    except Exception:
        database.update_contract_status(contract_id, "failed")
        raise

    # --------------------------------------
    # 7. Temporary legacy association
    # --------------------------------------

    # The current backend still calls get_chat_document(chat_id).
    # Keep this association until global retrieval is implemented.
    if chat_id:
        database.save_chat_document(
            chat_id=chat_id,
            filename=filename,
            file_path=str(pdf_path),
            vectorstore_path=str(vectorstore_directory)
        )

    # --------------------------------------
    # 8. Return processing details
    # --------------------------------------

    return {
        "document_id": contract_id,
        "filename": filename,
        "file_path": str(pdf_path),
        "vectorstore_path": str(vectorstore_directory),
        "chunks_count": len(chunks),
        "duplicate": False,
        "extraction_error": extraction_error
    }

# ==========================================
# 5. PAGE NAVIGATION + SIDEBAR
# ==========================================

if "current_page" not in st.session_state:
    st.session_state.current_page = "Dashboard"


def get_dashboard_payments():
    """Fetch payment milestones with their associated contract names."""
    with database.get_connection() as conn:
        rows = conn.execute("""
            SELECT
                p.id,
                p.contract_id,
                c.filename,
                p.description,
                p.amount,
                p.currency,
                p.due_date,
                p.status,
                p.paid_at
            FROM contract_payments AS p
            JOIN contracts AS c ON c.id = p.contract_id
            ORDER BY
                CASE WHEN p.due_date IS NULL THEN 1 ELSE 0 END,
                date(p.due_date) ASC
        """).fetchall()

    return [dict(row) for row in rows]


def get_dashboard_contracts():
    """
    Return library contracts while excluding the known legacy migration
    placeholder: failed records with no SHA-256 hash.
    """
    contracts = database.get_all_contracts()
    return [
        contract for contract in contracts
        if not (
            contract.get("status") == "failed"
            and not contract.get("file_hash")
        )
    ]


def render_dashboard():
    st.markdown(
        """
        <style>
        .block-container {padding-top:3rem;padding-bottom:2rem;}
        .pact-title{font-size:1.55rem;font-weight:700;margin-bottom:.15rem;}
        .pact-subtitle{color:var(--secondary-text-color);font-size:.88rem;margin-bottom:1.1rem;}
        .pact-stat{border:1px solid rgba(100,116,139,.3);border-radius:12px;padding:13px 14px 11px;min-height:108px;margin-bottom:9px;}
        .pact-stat-label{font-size:.82rem;font-weight:650;color:#172033;}
        .pact-stat-value{font-size:2rem;line-height:1.2;font-weight:750;text-align:center;margin:8px 0 3px;color:#172033;}
        .pact-stat-foot{font-size:.7rem;text-align:center;color:#475569;}
        .pact-blue{background:#e0f5fb;border-color:#78bdca;}
        .pact-green{background:#eaf9e9;border-color:#85c78a;}
        .pact-yellow{background:#fff7df;border-color:#dfc46c;}
        .pact-pink{background:#fff0f3;border-color:#d58a9b;}
        .pact-hero{border:1px solid rgba(167,139,250,.3);border-radius:17px;padding:18px;background:linear-gradient(135deg,#f4fbff 0%,#fff7fc 48%,#f3e8ff 100%);}
        .pact-hero-icon{text-align:center;font-size:2.1rem;}
        .pact-hero-title{text-align:center;font-size:1.3rem;font-weight:700;color:#171827;margin:3px 0;}
        .pact-hero-sub{text-align:center;color:#55576a;font-size:.8rem;margin-bottom:14px;}
        .pact-step{background:rgba(255,255,255,.94);border:1px solid rgba(148,163,184,.25);border-radius:10px;padding:10px;min-height:105px;}
        .pact-step-tag{display:inline-block;border:1px solid #d5d9e5;color:#586174;border-radius:5px;font-size:.67rem;padding:2px 6px;margin-bottom:10px;}
        .pact-step-title{font-weight:650;font-size:.8rem;color:#202337;margin-bottom:4px;}
        .pact-step-copy{color:#65697a;font-size:.7rem;line-height:1.35;}
        .pact-section{font-size:1.1rem;font-weight:700;margin:.65rem 0;}
        </style>
        """,
        unsafe_allow_html=True,
    )

    contracts = get_dashboard_contracts()
    payments = get_dashboard_payments()
    today = date.today()

    new_contracts = database.get_new_contract_count(days=30)
    upcoming_renewals = database.get_upcoming_renewal_count(days=30)
    payment_due_contracts = database.get_payment_due_contract_count()

    contract_due_count = 0
    for contract in contracts:
        end_date = contract.get("contract_end_date")
        if end_date:
            try:
                days_left = (date.fromisoformat(str(end_date)[:10]) - today).days
                if 0 <= days_left <= 30:
                    contract_due_count += 1
            except ValueError:
                pass

    st.markdown('<div class="pact-title">Dashboard</div>', unsafe_allow_html=True)
    st.markdown('<div class="pact-subtitle">Your central contract workspace at a glance.</div>', unsafe_allow_html=True)

    metric_col, hero_col = st.columns([0.8, 2.2], gap="medium")

    with metric_col:
        stat_cards = [
            ("New Contract", new_contracts, "Uploaded in last 30 days", "pact-blue"),
            ("Upcoming Renewal", upcoming_renewals, "Within next 30 days", "pact-green"),
            ("Contract Due", contract_due_count, "Ending in next 30 days", "pact-yellow"),
            ("Payment Due", payment_due_contracts, "Contracts with overdue payments", "pact-pink"),
        ]
        for label, value, foot, color in stat_cards:
            st.markdown(
                f'<div class="pact-stat {color}"><div class="pact-stat-label">{label}</div>'
                f'<div class="pact-stat-value">{value}</div><div class="pact-stat-foot">{foot}</div></div>',
                unsafe_allow_html=True,
            )

    with hero_col:
        st.markdown(
            '<div class="pact-hero"><div class="pact-hero-icon">✨</div>'
            '<div class="pact-hero-title">Manage your Contracts Effortlessly</div>'
            '<div class="pact-hero-sub">AI-powered contract management, organized in one place.</div>',
            unsafe_allow_html=True,
        )
        with st.form("dashboard_contract_upload", clear_on_submit=True):
            uploaded_contract = st.file_uploader(
                "Upload your contract PDF",
                type=["pdf"],
                accept_multiple_files=False,
                key="dashboard_contract_pdf",
            )
            submitted = st.form_submit_button("Upload contract", type="primary", use_container_width=True)
            if submitted:
                if uploaded_contract is None:
                    st.warning("Choose a PDF before uploading.")
                else:
                    try:
                        with st.spinner(f"Processing {uploaded_contract.name}..."):
                            result = process_uploaded_pdf(uploaded_contract, chat_id=None)
                        if result.get("duplicate"):
                            st.success(f"{result['filename']} already exists. Reusing its existing index.")
                        else:
                            st.success(f"{result['filename']} added. {result['chunks_count']} chunks indexed.")

                        if result.get("extraction_error"):
                            st.warning(
                                "The PDF was indexed, but Gemini could not extract "
                                f"contract dates/payment details: {result['extraction_error']}"
                            )
                        else:
                            st.info(
                                "Gemini extraction completed. Dates and payment "
                                "milestones are saved when they are stated in the PDF."
                            )
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Could not process the PDF: {exc}")

        st.markdown(
            '<div class="pact-step-copy" style="text-align:center;margin:0 0 12px;">Upload a PDF contract to add it to your central library.</div>',
            unsafe_allow_html=True,
        )
        step_cols = st.columns(3, gap="small")
        step_content = [
            ("Step 1", "Upload your contract", "Choose a PDF and add it to your library."),
            ("Step 2", "Process and index", "PactAI extracts text and prepares it for search."),
            ("Step 3", "Track your contract", "Review important dates and payment milestones."),
        ]
        for col, (tag, title, copy) in zip(step_cols, step_content):
            with col:
                st.markdown(
                    f'<div class="pact-step"><div class="pact-step-tag">{tag}</div>'
                    f'<div class="pact-step-title">{title}</div><div class="pact-step-copy">{copy}</div></div>',
                    unsafe_allow_html=True,
                )
        st.markdown("</div>", unsafe_allow_html=True)

    st.markdown('<div class="pact-section">All Contracts</div>', unsafe_allow_html=True)
    search_col, filter_col = st.columns([3, 1])
    with search_col:
        search_text = st.text_input("Search contracts", placeholder="Search by filename...", label_visibility="collapsed")
    with filter_col:
        status_filter = st.selectbox("Status", ["All", "Ready", "Processing", "Failed"], label_visibility="collapsed")

    visible_contracts = contracts
    if search_text.strip():
        visible_contracts = [c for c in visible_contracts if search_text.lower() in (c.get("filename") or "").lower()]
    if status_filter != "All":
        visible_contracts = [c for c in visible_contracts if (c.get("status") or "").lower() == status_filter.lower()]

    if visible_contracts:
        st.dataframe(
            [{
                "Contract": c.get("filename") or "Untitled",
                "Status": (c.get("status") or "unknown").title(),
                "Uploaded": (c.get("uploaded_at") or "—")[:10],
                "Renewal date": c.get("renewal_date") or "—",
                "Expiry date": c.get("contract_end_date") or "—",
            } for c in visible_contracts],
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("No contracts match your search or selected status.")

    pay_col, dates_col = st.columns(2, gap="large")
    with pay_col:
        st.markdown('<div class="pact-section">Payment Tracking</div>', unsafe_allow_html=True)
        if payments:
            payment_rows = []
            for p in payments:
                try:
                    amount = f"{p.get('currency') or 'INR'} {float(p.get('amount') or 0):,.2f}"
                except (TypeError, ValueError):
                    amount = "—"
                payment_rows.append({
                    "Contract": p.get("filename") or "Unknown",
                    "Milestone": p.get("description") or "—",
                    "Amount": amount,
                    "Due date": p.get("due_date") or "—",
                    "Status": (p.get("status") or "unknown").title(),
                })
            st.dataframe(payment_rows, use_container_width=True, hide_index=True)
        else:
            st.info("No payment milestones have been recorded yet.")

    with dates_col:
        st.markdown('<div class="pact-section">Renewals & Expiry</div>', unsafe_allow_html=True)
        date_rows = [
            {
                "Contract": c.get("filename") or "Untitled",
                "Renewal": c.get("renewal_date") or "—",
                "Expiry": c.get("contract_end_date") or "—",
            }
            for c in contracts if c.get("renewal_date") or c.get("contract_end_date")
        ]
        if date_rows:
            st.dataframe(date_rows, use_container_width=True, hide_index=True)
        else:
            st.info("No renewal or expiry dates have been recorded yet.")


with st.sidebar:
    st.markdown("## 🔖 PactAI")

    selected_page = st.radio(
        "Navigation",
        options=["Dashboard", "Chat"],
        key="current_page",
        label_visibility="collapsed",
    )

    if selected_page == "Chat":
        st.markdown("---")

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

        for chat in chats:
            chat_id = chat["id"]
            chat_title = chat["title"]
            is_active = chat_id == st.session_state.active_chat_id

            col1, col2 = st.columns([5, 1])

            with col1:
                label = f"▸ {chat_title}" if is_active else chat_title

                if st.button(
                    label,
                    key=f"open_{chat_id}",
                    use_container_width=True
                ):
                    open_chat(chat_id)

            with col2:
                if st.button("⋯", key=f"actions_{chat_id}"):
                    if st.session_state.selected_action_chat == chat_id:
                        st.session_state.selected_action_chat = None
                    else:
                        st.session_state.selected_action_chat = chat_id
                    st.rerun()

            if st.session_state.selected_action_chat == chat_id:
                with st.container(border=True):
                    if st.session_state.rename_chat_id == chat_id:
                        new_title = st.text_input(
                            "Rename conversation",
                            value=chat_title,
                            key=f"rename_input_{chat_id}"
                        )

                        col_save, col_cancel = st.columns(2)

                        with col_save:
                            if st.button("Save", key=f"save_{chat_id}"):
                                handle_rename(chat_id, new_title)

                        with col_cancel:
                            if st.button("Cancel", key=f"cancel_{chat_id}"):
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
# 6. PAGE ROUTING
# ==========================================

if st.session_state.current_page == "Dashboard":

    render_dashboard()

else:
    # ==========================================
    # 7. LOAD ACTIVE CHAT
    # ==========================================

    active_chat_id = st.session_state.active_chat_id

    current_chat = None
    chat_messages = []

    if active_chat_id:
        current_chat = database.get_chat(active_chat_id)
        chat_messages = database.get_chat_messages(active_chat_id)

    

    # ==========================================
    # 8. DISPLAY CHAT HISTORY
    # ==========================================

    if chat_messages:
        for message in chat_messages:
            role = message["role"]
            content = message["content"]

            with st.chat_message(role):
                st.markdown(content)
    else:
        st.caption("Ask questions about the contracts in your library.")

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
        message_text = user_input.text
        uploaded_files = user_input.files

        # Create a chat if none is active.
        if not st.session_state.active_chat_id:
            active_chat_id = database.create_chat()
            st.session_state.active_chat_id = active_chat_id
        else:
            active_chat_id = st.session_state.active_chat_id

        # Process uploaded PDFs.
        if uploaded_files:
            for uploaded_file in uploaded_files:
                try:
                    with st.spinner(f"Processing {uploaded_file.name}..."):
                        result = process_uploaded_pdf(
                            uploaded_file=uploaded_file,
                            chat_id=active_chat_id
                        )

                    if result.get("duplicate"):
                        st.success(
                            f"📄 {result['filename']} already exists in the "
                            "central Contract Library. Reusing its existing index."
                        )
                    else:
                        st.success(
                            f"📄 {result['filename']} added to the central "
                            "Contract Library! "
                            f"{result['chunks_count']} chunks created."
                        )

                except Exception as e:
                    st.error(
                        f"Failed to process {uploaded_file.name}: {e}"
                    )
                    st.exception(e)

        # Process the text message.
        if message_text and message_text.strip():
            database.save_message(
                active_chat_id,
                "user",
                message_text
            )

            current_chat = database.get_chat(active_chat_id)

            if current_chat and current_chat["title"] == "New Chat":
                try:
                    title = generate_chat_title(message_text)
                    database.rename_chat(active_chat_id, title)
                except Exception as e:
                    st.warning(f"Title generation failed: {e}")

            history = database.get_chat_messages(active_chat_id)

            try:
                with st.chat_message("assistant"):
                    with st.spinner("PactAI is thinking..."):
                        raw_response = get_response(
                            history,
                            active_chat_id
                        )
                        response = normalize_response(raw_response)

                    database.save_message(
                        active_chat_id,
                        "assistant",
                        response
                    )
                    st.markdown(response)

                st.rerun()

            except Exception as e:
                st.error(f"Response generation failed: {e}")
                st.exception(e)
