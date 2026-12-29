import { useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import { apiGet, apiPost, apiPatch, apiDelete, apiUpload, apiStream } from "../api/client";


const ACTIVE_CHAT_KEY = "pactai.activeChatId";

export default function Chat({ initialDraft, onDraftConsumed }) {
  const [chats, setChats] = useState([]);
  const [activeChatId, setActiveChatId] = useState(
    () => localStorage.getItem(ACTIVE_CHAT_KEY) || null
  );
  const [messages, setMessages] = useState([]);
  const [loadingChats, setLoadingChats] = useState(true);
  const [loadingMessages, setLoadingMessages] = useState(false);
  const [error, setError] = useState(null);

  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);

  // Upload-from-chat state
  const [uploading, setUploading] = useState(false);
  const [uploadNotice, setUploadNotice] = useState(null); // { type: "success"|"error", text }
  const fileInputRef = useRef(null);

  // Inline rename / delete state
  const [renamingId, setRenamingId] = useState(null);
  const [renameValue, setRenameValue] = useState("");
  const [confirmDeleteId, setConfirmDeleteId] = useState(null);

  const messagesEndRef = useRef(null);
  const inputRef = useRef(null);
  const renameInputRef = useRef(null);

  const persistActive = (id) => {
    setActiveChatId(id);
    if (id) localStorage.setItem(ACTIVE_CHAT_KEY, id);
    else localStorage.removeItem(ACTIVE_CHAT_KEY);
  };

  const loadChats = async () => {
    setLoadingChats(true);
    try {
      const data = await apiGet("/chats");
      const list = data.chats || [];
      setChats(list);
      if (!activeChatId || !list.some((c) => c.id === activeChatId)) {
        const first = list[0]?.id || null;
        persistActive(first);
      }
      setError(null);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoadingChats(false);
    }
  };

  const loadMessages = async (chatId) => {
    if (!chatId) {
      setMessages([]);
      return;
    }
    setLoadingMessages(true);
    try {
      const data = await apiGet(`/chats/${chatId}/messages`);
      setMessages(data.messages || []);
      setError(null);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoadingMessages(false);
    }
  };

  useEffect(() => {
    loadChats();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (activeChatId) loadMessages(activeChatId);
    else setMessages([]);
  }, [activeChatId]);

  useEffect(() => {
    if (initialDraft && initialDraft.trim()) {
      setDraft(initialDraft);
      if (onDraftConsumed) onDraftConsumed();
      setTimeout(() => {
        if (inputRef.current) inputRef.current.focus();
      }, 50);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialDraft]);

  useEffect(() => {
    if (messagesEndRef.current) {
      messagesEndRef.current.scrollIntoView({ behavior: "smooth" });
    }
  }, [messages]);

  useEffect(() => {
    if (renamingId && renameInputRef.current) {
      renameInputRef.current.focus();
      renameInputRef.current.select();
    }
  }, [renamingId]);

  // Auto-dismiss upload notice after 4 seconds
  useEffect(() => {
    if (!uploadNotice) return;
    const t = setTimeout(() => setUploadNotice(null), 4000);
    return () => clearTimeout(t);
  }, [uploadNotice]);

  const handleSelectChat = (id) => {
    if (renamingId === id) return;
    persistActive(id);
  };

  const handleNewChat = async () => {
    try {
      const data = await apiPost("/chats", { title: "New Chat" });
      const newId = data.chat.id;
      persistActive(newId);
      await loadChats();
      await loadMessages(newId);
    } catch (err) {
      setError(err.message);
    }
  };

  // ---- Upload from chat input ----
  const handleFileChange = async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;

    setUploadNotice(null);
    setUploading(true);
    try {
      const result = await apiUpload("/contracts/upload", file);
      if (result.duplicate) {
        setUploadNotice({
          type: "success",
          text: `📄 ${result.filename} already exists in the Contract Library. Reusing its existing index.`,
        });
      } else {
        setUploadNotice({
          type: "success",
          text: `📄 ${result.filename} added to the Contract Library! ${result.chunks_count} chunks created.`,
        });
      }
      if (result.extraction_error) {
        setUploadNotice({
          type: "error",
          text: `Indexed, but metadata extraction failed: ${result.extraction_error}`,
        });
      }
    } catch (err) {
      setUploadNotice({ type: "error", text: `Upload failed: ${err.message}` });
    } finally {
      setUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  // ---- Rename ----
  const startRename = (chat) => {
    setConfirmDeleteId(null);
    setRenamingId(chat.id);
    setRenameValue(chat.title || "");
  };

  const cancelRename = () => {
    setRenamingId(null);
    setRenameValue("");
  };

  const submitRename = async (chatId) => {
    const title = renameValue.trim();
    if (!title) return;
    try {
      const data = await apiPatch(`/chats/${chatId}`, { title });
      setChats((prev) =>
        prev.map((c) =>
          c.id === chatId ? { ...c, title: data.chat?.title || title } : c
        )
      );
      setRenamingId(null);
      setRenameValue("");
    } catch (err) {
      setError(err.message);
    }
  };

  // ---- Delete ----
  const requestDelete = (chatId) => {
    setRenamingId(null);
    setConfirmDeleteId(chatId);
  };

  const cancelDelete = () => {
    setConfirmDeleteId(null);
  };

  const submitDelete = async (chatId) => {
    try {
      await apiDelete(`/chats/${chatId}`);
      setConfirmDeleteId(null);

      const remaining = chats.filter((c) => c.id !== chatId);
      setChats(remaining);

      if (activeChatId === chatId) {
        const nextId = remaining[0]?.id || null;
        persistActive(nextId);
        if (nextId) await loadMessages(nextId);
        else setMessages([]);
      }
    } catch (err) {
      setError(err.message);
    }
  };

  const handleSend = async (e) => {
    e.preventDefault();
    const text = draft.trim();
    if (!text || !activeChatId || sending) return;

    setSending(true);
    setError(null);
    setDraft("");
    setUploadNotice(null);

    const tempUserId = `temp-u-${Date.now()}`;
    const tempAssistantId = `temp-a-${Date.now() + 1}`;
    const userMsgOptimistic = {
      id: tempUserId,
      chat_id: activeChatId,
      role: "user",
      content: text,
      created_at: new Date().toISOString(),
    };
    const assistantMsgOptimistic = {
      id: tempAssistantId,
      chat_id: activeChatId,
      role: "assistant",
      content: "",
      created_at: new Date().toISOString(),
    };

    setMessages((prev) => [...prev, userMsgOptimistic, assistantMsgOptimistic]);

    try {
      await apiStream(
        `/chats/${activeChatId}/messages/stream`,
        { message: text },
        {
          onToken: (token) => {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === tempAssistantId
                  ? { ...m, content: (m.content || "") + token }
                  : m
              )
            );
          },
          onDone: (data) => {
            setMessages((prev) => {
              const withoutTemp = prev.filter(
                (m) => m.id !== tempUserId && m.id !== tempAssistantId
              );
              const next = [...withoutTemp];
              if (data.user_message) next.push(data.user_message);
              if (data.assistant_message) next.push(data.assistant_message);
              return next;
            });
            if (data.chat_title) {
              setChats((prev) =>
                prev.map((c) =>
                  c.id === activeChatId ? { ...c, title: data.chat_title } : c
                )
              );
            }
          },
          onError: (detail) => {
            setError(detail);
            loadMessages(activeChatId).catch(() => {});
          },
        }
      );
    } catch (err) {
      setError(err.message || "Stream failed");
    } finally {
      setSending(false);
    }
  };

  if (loadingChats && chats.length === 0) {
    return <p className="empty">Loading chats…</p>;
  }

  return (
    <section className="chat-page">
      <div className="chat-shell">
        {/* Left: conversations */}
        <aside className="chat-list">
          <div className="chat-list-head">
            <span className="card-title">Conversations</span>
            <button
              className="new-chat-btn compact"
              onClick={handleNewChat}
              title="Start a new chat"
            >
              ＋
            </button>
          </div>

          {chats.length === 0 ? (
            <p className="empty">No conversations yet.</p>
          ) : (
            <ul>
              {chats.map((c) => {
                const isActive = c.id === activeChatId;
                const isRenaming = renamingId === c.id;
                const isConfirmingDelete = confirmDeleteId === c.id;

                if (isRenaming) {
                  return (
                    <li key={c.id} className="chat-item renaming">
                      <input
                        ref={renameInputRef}
                        className="rename-input"
                        type="text"
                        value={renameValue}
                        onChange={(e) => setRenameValue(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") submitRename(c.id);
                          if (e.key === "Escape") cancelRename();
                        }}
                      />
                      <div className="chat-item-actions">
                        <button
                          className="icon-btn save"
                          onClick={() => submitRename(c.id)}
                          title="Save"
                        >
                          ✓
                        </button>
                        <button
                          className="icon-btn"
                          onClick={cancelRename}
                          title="Cancel"
                        >
                          ✕
                        </button>
                      </div>
                    </li>
                  );
                }

                if (isConfirmingDelete) {
                  return (
                    <li key={c.id} className="chat-item confirming-delete">
                      <div className="confirm-delete-row">
                        <span className="confirm-text">Delete this chat?</span>
                        <div className="chat-item-actions">
                          <button
                            className="icon-btn danger"
                            onClick={() => submitDelete(c.id)}
                            title="Confirm delete"
                          >
                            Delete
                          </button>
                          <button
                            className="icon-btn"
                            onClick={cancelDelete}
                            title="Cancel"
                          >
                            Cancel
                          </button>
                        </div>
                      </div>
                    </li>
                  );
                }

                return (
                  <li key={c.id} className={`chat-item ${isActive ? "active" : ""}`}>
                    <button
                      className={`chat-select-btn ${isActive ? "active" : ""}`}
                      onClick={() => handleSelectChat(c.id)}
                      title={c.title}
                    >
                      {c.title || "Untitled"}
                    </button>
                    <div className="chat-item-actions">
                      <button
                        className="icon-btn"
                        onClick={() => startRename(c)}
                        title="Rename chat"
                      >
                        ✎
                      </button>
                      <button
                        className="icon-btn danger"
                        onClick={() => requestDelete(c.id)}
                        title="Delete chat"
                      >
                        🗑
                      </button>
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </aside>

        {/* Right: messages + input */}
        <div className="chat-messages-panel">
          {error && <p className="error">{error}</p>}

          <div className="messages-scroll">
            {loadingMessages ? (
              <p className="empty">Loading messages…</p>
            ) : messages.length === 0 ? (
              <div className="chat-empty">
                <div className="chat-empty-icon">💬</div>
                <p className="empty">
                  {activeChatId
                    ? "No messages yet. Ask about your contracts."
                    : "Create a new chat to start."}
                </p>
              </div>
            ) : (
              <ul className="message-list">
                {messages.map((m) => (
                  <li key={m.id} className={`message ${m.role}`}>
                    <div className="message-role">
                      {m.role === "user" ? "You" : "PactAI"}
                    </div>
                    <div className="message-content">
                      {m.role === "assistant" ? (
                        <ReactMarkdown>{m.content || ""}</ReactMarkdown>
                      ) : (
                        m.content
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            )}
            <div ref={messagesEndRef} />
          </div>

          {/* Upload notice */}
          {uploadNotice && (
            <div
              className={
                uploadNotice.type === "success"
                  ? "upload-success"
                  : "error"
              }
              style={{
                marginBottom: 10,
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                gap: 10,
              }}
            >
              <span>{uploadNotice.text}</span>
              <button
                type="button"
                onClick={() => setUploadNotice(null)}
                style={{
                  background: "transparent",
                  border: "none",
                  color: "inherit",
                  cursor: "pointer",
                  fontSize: "0.9rem",
                  lineHeight: 1,
                }}
                title="Dismiss"
              >
                ✕
              </button>
            </div>
          )}

          <form className="chat-input-row" onSubmit={handleSend}>
            <input
              ref={fileInputRef}
              type="file"
              accept="application/pdf,.pdf"
              className="chat-file-input"
              onChange={handleFileChange}
              disabled={uploading}
            />
            <button
              type="button"
              className="attach-btn"
              onClick={() => fileInputRef.current?.click()}
              disabled={uploading}
              title={uploading ? "Uploading…" : "Upload a contract PDF"}
            >
              {uploading ? "…" : "📎"}
            </button>
            <input
              ref={inputRef}
              type="text"
              placeholder={
                activeChatId
                  ? "Message PactAI…"
                  : "Create a chat to start messaging…"
              }
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              disabled={!activeChatId || sending}
            />
            <button
              type="submit"
              disabled={!activeChatId || sending || !draft.trim()}
            >
              {sending ? "Sending…" : "Send"}
            </button>
          </form>
        </div>
      </div>
    </section>
  );
}