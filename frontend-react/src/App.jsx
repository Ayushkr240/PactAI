import { useEffect, useState } from "react";
import { apiGet } from "./api/client";
import Dashboard from "./pages/Dashboard";
import Chat from "./pages/Chat";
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
  const [health, setHealth] = useState({ state: "loading" });
  const [page, setPage] = useState("Dashboard");
  const [chatDraft, setChatDraft] = useState("");

  useEffect(() => {
    let cancelled = false;
    apiGet("/health")
      .then((data) => {
        if (!cancelled) setHealth({ state: "ok", data });
      })
      .catch((err) => {
        if (!cancelled) setHealth({ state: "error", message: err.message });
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const handleAskPactAI = (text) => {
    setChatDraft(text || "");
    setPage("Chat");
  };

  return (
    <div className="pact-app">
      {/* Top Navigation Bar — always expanded */}
      <header className="pact-topnav">
        <div className="topnav-left">
                    <div className="pact-brand">
            <span className="brand-icon">
              <svg
                width="18"
                height="18"
                viewBox="0 0 24 24"
                fill="none"
                xmlns="http://www.w3.org/2000/svg"
              >
                <defs>
                  <linearGradient id="brand-leaf" x1="2" y1="2" x2="22" y2="22" gradientUnits="userSpaceOnUse">
                    <stop stopColor="#a78bfa" />
                    <stop offset="1" stopColor="#ec4899" />
                  </linearGradient>
                </defs>
                <path
                  d="M20.24 12.24a6 6 0 0 0-8.49-8.49L5 10.5V19h8.5l6.74-6.76Z"
                  stroke="url(#brand-leaf)"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  fill="rgba(139, 92, 246, 0.15)"
                />
                <path
                  d="M16 8 2 22"
                  stroke="url(#brand-leaf)"
                  strokeWidth="2"
                  strokeLinecap="round"
                />
                <path
                  d="M17.5 15H9"
                  stroke="url(#brand-leaf)"
                  strokeWidth="2"
                  strokeLinecap="round"
                />
              </svg>
            </span>
            <span className="brand-text">
              Pact<span className="brand-accent">AI</span>
            </span>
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
            <div className="pact-avatar">A</div>
            <div className="pact-user-info">
              <span className="pact-user-name">Ayush</span>
              {health.state === "error" && (
                <span className="pact-health error" title={health.message}>
                  ● offline
                </span>
              )}
            </div>
          </div>

          <button className="topnav-icon-btn" title="Settings">
            {NAV_ICONS.Settings}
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