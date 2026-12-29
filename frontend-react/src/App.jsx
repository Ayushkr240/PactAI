import { useEffect, useState } from "react";
import { apiGet, getToken, getStoredUser, clearAuth } from "./api/client";
import Dashboard from "./pages/Dashboard";
import Chat from "./pages/Chat";
import Login from "./pages/Login";
import "./App.css";

const NAV_ICONS = {
  Dashboard: (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <rect x="3" y="3" width="7" height="7" rx="1.5" />
      <rect x="14" y="3" width="7" height="7" rx="1.5" />
      <rect x="3" y="14" width="7" height="7" rx="1.5" />
      <rect x="14" y="14" width="7" height="7" rx="1.5" />
    </svg>
  ),
  Chat: (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
    </svg>
  ),
  Settings: (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <circle cx="12" cy="12" r="3" />
      <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" />
    </svg>
  ),
};

export default function App() {
  const [user, setUser] = useState(getStoredUser());
  const [authReady, setAuthReady] = useState(false);
  const [page, setPage] = useState("Dashboard");
  const [chatDraft, setChatDraft] = useState("");

  // Verify stored token on mount
  useEffect(() => {
    const token = getToken();
    if (!token) {
      setAuthReady(true);
      return;
    }
    apiGet("/auth/me")
      .then((data) => {
        setUser(data.user);
      })
      .catch(() => {
        clearAuth();
        setUser(null);
      })
      .finally(() => setAuthReady(true));
  }, []);

  // Listen for 401 events from client.js
  useEffect(() => {
    const onAuthChanged = () => {
      setUser(getStoredUser());
    };
    window.addEventListener("pactai-auth-changed", onAuthChanged);
    return () => window.removeEventListener("pactai-auth-changed", onAuthChanged);
  }, []);

  const handleLogout = () => {
    clearAuth();
    setUser(null);
    setPage("Dashboard");
  };

  const handleAskPactAI = (text) => {
    setChatDraft(text || "");
    setPage("Chat");
  };

  if (!authReady) {
    return (
      <div className="auth-screen">
        <p className="empty">Loading…</p>
      </div>
    );
  }

  if (!user) {
    return <Login onAuth={(u) => setUser(u)} />;
  }

  const displayName = user.name || user.email?.split("@")[0] || "User";
  const initial = displayName.slice(0, 1).toUpperCase();

  return (
    <div className="pact-app">
      <header className="pact-topnav">
        <div className="topnav-left">
          <div className="pact-brand">
            <span className="brand-mark">🍃</span>
            <span>PactAI</span>
          </div>

          <nav className="topnav-links">
            <button
              className={page === "Dashboard" ? "active" : ""}
              onClick={() => setPage("Dashboard")}
            >
              {NAV_ICONS.Dashboard}
              <span>Dashboard</span>
            </button>
            <button
              className={page === "Chat" ? "active" : ""}
              onClick={() => setPage("Chat")}
            >
              {NAV_ICONS.Chat}
              <span>Chat</span>
            </button>
          </nav>
        </div>

        <div className="topnav-right">
          <div className="pact-user-block">
            <div className="pact-avatar">{initial}</div>
            <div className="pact-user-info">
              <span className="pact-user-name">{displayName}</span>
            </div>
          </div>

          <button className="topnav-icon-btn" title="Settings">
            {NAV_ICONS.Settings}
          </button>

          <button className="topnav-logout-btn" onClick={handleLogout} title="Log out">
            Logout
          </button>
        </div>
      </header>

      <main className="pact-main">
        {page === "Dashboard" && <Dashboard onAskPactAI={handleAskPactAI} />}
        {page === "Chat" && (
          <Chat
            initialDraft={chatDraft}
            onDraftConsumed={() => setChatDraft("")}
          />
        )}
      </main>
    </div>
  );
}