import { useEffect, useMemo, useRef, useState } from "react";
import { apiGet, apiUpload, apiDelete } from "../api/client";

function formatAmount(currency, amount) {
  const num = Number(amount || 0);
  if (Number.isNaN(num)) return "—";
  return `${currency || "INR"} ${num.toLocaleString("en-IN", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

function formatDate(value) {
  if (!value) return "—";
  return String(value).slice(0, 10);
}

export default function Dashboard({ onAskPactAI }) {
  const [summary, setSummary] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const [search, setSearch] = useState("");
  const [statusTab, setStatusTab] = useState("All");
  const [paymentTab, setPaymentTab] = useState("All");
  const [askText, setAskText] = useState("");

  const [uploading, setUploading] = useState(false);
  const [uploadMessage, setUploadMessage] = useState(null);
  const [uploadError, setUploadError] = useState(null);

  const [confirmDeleteId, setConfirmDeleteId] = useState(null);
  const [deletingId, setDeletingId] = useState(null);

  const fileInputRef = useRef(null);

  const refresh = () => {
    setLoading(true);
    return apiGet("/dashboard/summary")
      .then((data) => {
        setSummary(data);
        setError(null);
      })
      .catch((err) => setError(err.message))
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    apiGet("/dashboard/summary")
      .then((data) => {
        if (!cancelled) {
          setSummary(data);
          setError(null);
        }
      })
      .catch((err) => {
        if (!cancelled) setError(err.message);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const uploadPdfFile = async (file) => {
    setUploadMessage(null);
    setUploadError(null);
    if (!file) return;

    setUploading(true);
    try {
      const result = await apiUpload("/contracts/upload", file);
      if (result.duplicate) {
        setUploadMessage(
          `${result.filename} already exists. Reusing its existing index.`
        );
      } else {
        setUploadMessage(
          `${result.filename} added. ${result.chunks_count} chunks indexed.`
        );
      }
      if (result.extraction_error) {
        setUploadError(
          `PDF indexed, but Gemini could not extract dates/payments: ${result.extraction_error}`
        );
      }
      if (fileInputRef.current) fileInputRef.current.value = "";
      await refresh();
    } catch (err) {
      setUploadError(err.message);
    } finally {
      setUploading(false);
    }
  };

  const handleDeleteContract = async (contractId) => {
    console.log("[delete] start", contractId);
    setDeletingId(contractId);
    setUploadError(null);
    try {
      await apiDelete(`/contracts/${contractId}`);
      console.log("[delete] success", contractId);
      setConfirmDeleteId(null);
      await refresh();
    } catch (err) {
      console.log("[delete] error", err.message);
      setUploadError(`Delete failed: ${err.message}`);
    } finally {
      setDeletingId(null);
    }
  };

  const handleDownloadContract = async (contract) => {
    const baseUrl = import.meta.env.VITE_API_URL || "http://localhost:8000";
    const token = localStorage.getItem("pactai.token");
    try {
      const res = await fetch(`${baseUrl}/contracts/${contract.id}/download`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!res.ok) {
        setUploadError("Download failed.");
        return;
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = contract.filename || "contract.pdf";
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setUploadError(`Download failed: ${err.message}`);
    }
  };

  const handleQuickAsk = (e) => {
    e.preventDefault();
    const text = askText.trim();
    if (!text) return;
    if (onAskPactAI) onAskPactAI(text);
    setAskText("");
  };

  const contracts = summary?.contracts ?? [];
  const payments = summary?.payments ?? [];
  const dateRows = summary?.date_rows ?? [];
  const counts = summary?.counts ?? {
    new_contracts: 0,
    upcoming_renewals: 0,
    contract_due: 0,
    payment_due: 0,
  };

  const totalContracts = contracts.length;

  const visibleContracts = useMemo(() => {
    let list = contracts;
    const q = search.trim().toLowerCase();
    if (q) {
      list = list.filter((c) =>
        (c.filename || "").toLowerCase().includes(q)
      );
    }
    if (statusTab !== "All") {
      list = list.filter(
        (c) => (c.status || "").toLowerCase() === statusTab.toLowerCase()
      );
    }
    return list;
  }, [contracts, search, statusTab]);

  const visiblePayments = useMemo(() => {
    if (paymentTab === "All") return payments;
    return payments.filter(
      (p) => (p.status || "").toLowerCase() === paymentTab.toLowerCase()
    );
  }, [payments, paymentTab]);

  if (loading && !summary) {
    return <p className="empty">Loading dashboard…</p>;
  }

  if (error) {
    return <p className="error">Could not load dashboard: {error}</p>;
  }

  return (
    <section className="dash-root">
      <div className="dash-toprow">
        <div />
        <form className="quick-ask" onSubmit={handleQuickAsk}>
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
            <circle cx="11" cy="11" r="8" />
            <line x1="21" y1="21" x2="16.65" y2="16.65" />
          </svg>
          <input
            type="text"
            placeholder="Ask PactAI anything…"
            value={askText}
            onChange={(e) => setAskText(e.target.value)}
          />
        </form>
      </div>

      <div className="dash-grid dash-grid-2col">
        <div className="dash-col">
          <div className="glass-card total-card">
            <div className="card-head">
              <span className="card-title">Total Contracts</span>
              <span className="card-pill">30D</span>
            </div>
            <div className="total-number">{totalContracts}</div>
            <div className="card-sub">
              {counts.new_contracts} uploaded in last 30 days
            </div>
          </div>

          <div className="glass-card renewals-card">
            <div className="card-head">
              <span className="card-title">Renewals &amp; Expiry</span>
              <span className="card-pill">{dateRows.length} dates</span>
            </div>

            {dateRows.length ? (
              <div className="mini-grid">
                {dateRows.map((row, i) => (
                  <div key={i} className="mini-card">
                    <div className="mini-file" title={row.contract}>
                      {row.contract}
                    </div>
                    {row.renewal && (
                      <div className="mini-date">
                        <span className="mini-tag renew">Renewal</span>
                        {row.renewal}
                      </div>
                    )}
                    {row.expiry && (
                      <div className="mini-date">
                        <span className="mini-tag expire">Expiry</span>
                        {row.expiry}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            ) : (
              <p className="empty">No renewal or expiry dates recorded yet.</p>
            )}
          </div>
        </div>

        <div className="glass-card payment-card">
          <div className="card-head">
            <span className="card-title">Payment Tracking</span>
          </div>
          <div className="pill-group small">
            {["All", "Pending", "Paid"].map((tab) => (
              <button
                key={tab}
                className={`pill-btn ${paymentTab === tab ? "active" : ""}`}
                onClick={() => setPaymentTab(tab)}
              >
                {tab}
              </button>
            ))}
          </div>

          {visiblePayments.length ? (
            <ul className="payment-list">
              {visiblePayments.map((p) => (
                <li key={p.id} className="payment-row">
                  <div className="payment-avatar">
                    {(p.filename || "?").slice(0, 1).toUpperCase()}
                  </div>
                  <div className="payment-info">
                    <div className="payment-name">
                      {p.description || p.filename}
                    </div>
                    <div className="payment-file">{p.filename}</div>
                  </div>
                  <div className="payment-right">
                    <div className="payment-amount">
                      {formatAmount(p.currency, p.amount)}
                    </div>
                    <div
                      className={`payment-status ${
                        p.status === "paid" ? "paid" : "pending"
                      }`}
                    >
                      {p.due_date ? formatDate(p.due_date) : p.status}
                    </div>
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <p className="empty">No payments in this tab.</p>
          )}
        </div>
      </div>

      <div className="glass-card contracts-panel">
        <div className="contracts-toolbar">
          <input
            ref={fileInputRef}
            type="file"
            accept="application/pdf,.pdf"
            className="hidden-file-input"
            onChange={(e) => {
              const f = e.target.files?.[0] || null;
              if (f) uploadPdfFile(f);
            }}
            disabled={uploading}
          />

          <button
            type="button"
            className="pact-btn-grad"
            disabled={uploading}
            onClick={() => fileInputRef.current?.click()}
          >
            {uploading ? "Uploading…" : "Upload contract"}
          </button>

          <div className="contracts-search">
            <input
              type="text"
              placeholder="Search by filename…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>
        </div>

        {uploadMessage && <p className="upload-success">{uploadMessage}</p>}
        {uploadError && <p className="error">{uploadError}</p>}

        <div className="contracts-head">
          <span className="card-title">All Contracts</span>
          <span className="card-pill">{visibleContracts.length} shown</span>
        </div>

        <div className="pill-group" style={{ marginBottom: "8px" }}>
          {["All", "Ready", "Processing"].map((tab) => (
            <button
              key={tab}
              className={`pill-btn ${statusTab === tab ? "active" : ""}`}
              onClick={() => setStatusTab(tab)}
            >
              {tab}
            </button>
          ))}
        </div>

        {visibleContracts.length ? (
          <table className="pact-table">
            <thead>
              <tr>
                <th>Contract</th>
                <th>Status</th>
                <th>Uploaded</th>
                <th>Renewal</th>
                <th>Expiry</th>
                <th style={{ width: "100px" }}>Actions</th>
              </tr>
            </thead>
            <tbody>
              {visibleContracts.map((c) => (
                <tr key={c.id}>
                  <td
                    className="contract-name-cell"
                    style={{ cursor: "pointer" }}
                    onClick={() => handleDownloadContract(c)}
                    title={`Download ${c.filename || "contract PDF"}`}
                  >
                    {c.filename || "Untitled"}
                  </td>
                  <td>
                    <span className={`status-dot ${c.status || "unknown"}`}>
                      {(c.status || "unknown")[0].toUpperCase() +
                        (c.status || "unknown").slice(1)}
                    </span>
                  </td>
                  <td>{formatDate(c.uploaded_at)}</td>
                  <td>{c.renewal_date || "—"}</td>
                  <td>{c.contract_end_date || "—"}</td>
                  <td className="delete-cell">
                    {confirmDeleteId === c.id ? (
                      <div className="delete-confirm">
                        <button
                          type="button"
                          className="icon-btn danger"
                          disabled={deletingId === c.id}
                          onClick={(e) => {
                            e.stopPropagation();
                            handleDeleteContract(c.id);
                          }}
                          title="Confirm delete"
                        >
                          {deletingId === c.id ? "…" : "✓"}
                        </button>
                        <button
                          type="button"
                          className="icon-btn"
                          disabled={deletingId === c.id}
                          onClick={(e) => {
                            e.stopPropagation();
                            setConfirmDeleteId(null);
                          }}
                          title="Cancel"
                        >
                          ✕
                        </button>
                      </div>
                    ) : (
                      <button
                        type="button"
                        className="icon-btn trash-btn"
                        onClick={(e) => {
                          e.stopPropagation();
                          setConfirmDeleteId(c.id);
                        }}
                        title="Delete contract"
                      >
                        <svg
                          width="16"
                          height="16"
                          viewBox="0 0 24 24"
                          fill="none"
                          stroke="currentColor"
                          strokeWidth="2"
                          strokeLinecap="round"
                          strokeLinejoin="round"
                        >
                          <polyline points="3 6 5 6 21 6" />
                          <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />
                          <line x1="10" y1="11" x2="10" y2="17" />
                          <line x1="14" y1="11" x2="14" y2="17" />
                        </svg>
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p className="empty">No contracts match your search or status filter.</p>
        )}
      </div>

      <button
        className="ai-orb-fab"
        onClick={() => onAskPactAI && onAskPactAI("Summarize my contracts")}
        title="Ask PactAI"
      >
        <span className="ai-orb-glow" />
        <svg
          className="ai-orb-icon"
          width="22"
          height="22"
          viewBox="0 0 24 24"
          fill="none"
          xmlns="http://www.w3.org/2000/svg"
        >
          <path
            d="M12 2L14.4 9.6L22 12L14.4 14.4L12 22L9.6 14.4L2 12L9.6 9.6L12 2Z"
            fill="url(#orb-grad)"
          />
          <defs>
            <linearGradient id="orb-grad" x1="2" y1="2" x2="22" y2="22" gradientUnits="userSpaceOnUse">
              <stop stopColor="#c4b5fd" />
              <stop offset="1" stopColor="#f472b6" />
            </linearGradient>
          </defs>
        </svg>
      </button>
    </section>
  );
}