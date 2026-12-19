"use client";

import { useRouter } from "next/navigation";
import { FormEvent, useEffect, useState } from "react";
import {
  Runbook,
  RunbookSearchResult,
  Ticket,
  approveTicket,
  createTicket,
  getTicket,
  listRunbooks,
  listTickets,
  searchRunbooks,
  streamTicketTriage,
  uploadRunbook,
} from "@/lib/api";

const TRIAGE_NODES = [
  "classify",
  "retrieve",
  "draft_resolution",
  "human_review",
  "notify",
];

function badge(value: string | null, kind: "status" | "severity") {
  const text = value ?? "unset";
  const colors =
    kind === "severity"
      ? text === "critical"
        ? "border-red-400/30 bg-red-400/10 text-red-300"
        : text === "high"
          ? "border-orange-400/30 bg-orange-400/10 text-orange-300"
          : "border-sky-400/30 bg-sky-400/10 text-sky-300"
      : text === "awaiting_approval"
        ? "border-amber-400/30 bg-amber-400/10 text-amber-300"
        : "border-emerald-400/30 bg-emerald-400/10 text-emerald-300";
  return (
    <span className={`rounded-full border px-2 py-0.5 text-xs ${colors}`}>
      {text.replaceAll("_", " ")}
    </span>
  );
}

export default function Dashboard() {
  const router = useRouter();
  const [ready, setReady] = useState(false);
  const [userEmail, setUserEmail] = useState("Operator");
  const [tickets, setTickets] = useState<Ticket[]>([]);
  const [runbooks, setRunbooks] = useState<Runbook[]>([]);
  const [selectedTicket, setSelectedTicket] = useState<Ticket | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const [ticketTitle, setTicketTitle] = useState("");
  const [ticketDescription, setTicketDescription] = useState("");
  const [runbookTitle, setRunbookTitle] = useState("");
  const [runbookFile, setRunbookFile] = useState<File | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [topK, setTopK] = useState(5);
  const [searchResults, setSearchResults] = useState<RunbookSearchResult[]>([]);
  const [nodes, setNodes] = useState<string[]>([]);
  const [triageError, setTriageError] = useState("");
  const [awaitingApproval, setAwaitingApproval] = useState(false);
  const [editedResolution, setEditedResolution] = useState("");

  useEffect(() => {
    let active = true;
    async function validate() {
      const token = localStorage.getItem("opspilot_token");
      if (!token) {
        router.replace("/login");
        return;
      }
      try {
        await listTickets();
        if (!active) return;
        setUserEmail(localStorage.getItem("opspilot_email") ?? "Operator");
        const [ticketRows, runbookRows] = await Promise.all([
          listTickets(),
          listRunbooks(),
        ]);
        if (!active) return;
        setTickets(ticketRows);
        setRunbooks(runbookRows);
        setReady(true);
      } catch (err) {
        if (!active) return;
        const status = (err as { status?: number }).status;
        if (status === 401) {
          localStorage.removeItem("opspilot_token");
          router.replace("/login");
        } else {
          setError(err instanceof Error ? err.message : "Unable to load dashboard");
          setReady(true);
        }
      }
    }
    void validate();
    return () => {
      active = false;
    };
  }, [router]);

  function logout() {
    localStorage.removeItem("opspilot_token");
    localStorage.removeItem("opspilot_email");
    router.replace("/login");
  }

  async function refreshTickets() {
    setTickets(await listTickets());
  }

  async function handleCreate(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await createTicket({
        title: ticketTitle,
        description: ticketDescription || null,
      });
      setTicketTitle("");
      setTicketDescription("");
      setCreateOpen(false);
      await refreshTickets();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to create ticket");
    } finally {
      setBusy(false);
    }
  }

  async function inspectTicket(ticketId: string) {
    try {
      setSelectedTicket(await getTicket(ticketId));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to load ticket");
    }
  }

  async function handleUpload(event: FormEvent) {
    event.preventDefault();
    if (!runbookFile) return;
    setBusy(true);
    setError("");
    try {
      await uploadRunbook(runbookTitle, runbookFile);
      setRunbookTitle("");
      setRunbookFile(null);
      setRunbooks(await listRunbooks());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to upload runbook");
    } finally {
      setBusy(false);
    }
  }

  async function handleSearch(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      setSearchResults(await searchRunbooks({ query: searchQuery, top_k: topK }));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Search failed");
    } finally {
      setBusy(false);
    }
  }

  async function startTriage(ticket: Ticket) {
    const token = localStorage.getItem("opspilot_token");
    if (!token) {
      router.replace("/login");
      return;
    }
    setDrawerOpen(true);
    setSelectedTicket(ticket);
    setNodes([]);
    setAwaitingApproval(false);
    setEditedResolution("");
    setTriageError("");
    try {
      await streamTicketTriage(ticket.id, token, (message) => {
        if (message.event === "node_progress" && typeof message.data === "object" && message.data) {
          const node = (message.data as { node?: string }).node;
          if (node) setNodes((current) => (current.includes(node) ? current : [...current, node]));
        } else if (message.event === "interrupt" && typeof message.data === "object" && message.data) {
          const interrupt = message.data as { draft_resolution?: string };
          setEditedResolution(interrupt.draft_resolution ?? "");
          setAwaitingApproval(true);
        }
      });
      await refreshTickets();
      setSelectedTicket(await getTicket(ticket.id));
    } catch (err) {
      setTriageError(err instanceof Error ? err.message : "Triage failed");
    }
  }

  async function decideApproval(approved: boolean) {
    if (!selectedTicket) return;
    setBusy(true);
    setTriageError("");
    try {
      await approveTicket(selectedTicket.id, {
        approved,
        edited_resolution: approved ? editedResolution || null : null,
      });
      setAwaitingApproval(false);
      await refreshTickets();
      setSelectedTicket(await getTicket(selectedTicket.id));
    } catch (err) {
      setTriageError(err instanceof Error ? err.message : "Decision failed");
    } finally {
      setBusy(false);
    }
  }

  if (!ready) {
    return (
      <main className="grid min-h-screen place-items-center bg-[#090b10] text-sm text-slate-400">
        Checking session…
      </main>
    );
  }

  return (
    <main className="min-h-screen bg-[#090b10] text-slate-100">
      <header className="border-b border-white/8 bg-[#0d1017]/95">
        <div className="mx-auto flex h-16 max-w-7xl items-center justify-between px-5 sm:px-8">
          <div className="flex items-center gap-3">
            <div className="grid size-8 place-items-center rounded-md border border-cyan-400/30 bg-cyan-400/10 font-mono text-sm font-bold text-cyan-300">OP</div>
            <span className="font-semibold tracking-tight">OpsPilot</span>
          </div>
          <div className="flex items-center gap-3">
            <div className="hidden text-right sm:block">
              <p className="text-xs text-slate-500">Signed in as</p>
              <p className="max-w-48 truncate text-sm text-slate-300">{userEmail}</p>
            </div>
            <button type="button" onClick={logout} className="rounded-md border border-white/10 px-3 py-2 text-sm text-slate-300 hover:bg-white/5">Logout</button>
          </div>
        </div>
      </header>

      <div className="mx-auto max-w-[1440px] px-5 py-8 sm:px-8">
        <div className="mb-7">
          <p className="mb-2 font-mono text-xs uppercase tracking-[0.2em] text-cyan-400">Operations console</p>
          <h1 className="text-2xl font-semibold tracking-tight">Overview</h1>
        </div>
        {error && <div className="mb-5 rounded-md border border-red-400/30 bg-red-400/10 px-4 py-3 text-sm text-red-300">{error}</div>}

        <div className="grid gap-5 xl:grid-cols-[1fr_380px]">
          <section className="rounded-lg border border-white/8 bg-[#0d1017]">
            <div className="flex items-center justify-between border-b border-white/8 px-5 py-4">
              <h2 className="font-medium">Tickets workspace</h2>
              <button type="button" onClick={() => setCreateOpen(true)} className="rounded-md bg-cyan-500 px-3 py-2 text-sm font-medium text-slate-950 hover:bg-cyan-400">Create ticket</button>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="text-xs uppercase text-slate-500">
                  <tr><th className="px-5 py-3">Ticket</th><th>Status</th><th>Severity</th><th></th></tr>
                </thead>
                <tbody className="divide-y divide-white/8">
                  {tickets.map((ticket) => (
                    <tr key={ticket.id} className="hover:bg-white/[0.025]">
                      <td className="px-5 py-4"><button type="button" onClick={() => void inspectTicket(ticket.id)} className="text-left font-medium text-slate-200 hover:text-cyan-300">{ticket.title}</button></td>
                      <td>{badge(ticket.status, "status")}</td>
                      <td>{badge(ticket.severity, "severity")}</td>
                      <td className="pr-5 text-right"><button type="button" onClick={() => void startTriage(ticket)} className="rounded border border-cyan-400/30 px-2 py-1 text-xs text-cyan-300 hover:bg-cyan-400/10">Triage</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {!tickets.length && <p className="px-5 py-10 text-center text-sm text-slate-500">No tickets yet.</p>}
            </div>
            {selectedTicket && (
              <div className="border-t border-white/8 px-5 py-4">
                <div className="flex items-start justify-between gap-4">
                  <div><p className="text-xs uppercase tracking-wide text-slate-500">Ticket detail</p><h3 className="mt-1 font-medium">{selectedTicket.title}</h3></div>
                  <button type="button" onClick={() => setSelectedTicket(null)} className="text-slate-500 hover:text-slate-300">Close</button>
                </div>
                <p className="mt-3 text-sm text-slate-400">{selectedTicket.description || "No description"}</p>
                <div className="mt-3 flex gap-2">{badge(selectedTicket.status, "status")}{badge(selectedTicket.severity, "severity")}</div>
                {selectedTicket.draft_resolution && <pre className="mt-4 whitespace-pre-wrap rounded-md bg-black/20 p-3 text-sm text-slate-300">{selectedTicket.draft_resolution}</pre>}
              </div>
            )}
          </section>

          <section className="rounded-lg border border-white/8 bg-[#0d1017]">
            <div className="border-b border-white/8 px-5 py-4"><h2 className="font-medium">Runbooks workspace</h2></div>
            <form onSubmit={handleUpload} className="grid gap-3 border-b border-white/8 p-5">
              <input value={runbookTitle} onChange={(e) => setRunbookTitle(e.target.value)} required placeholder="Runbook title" className="rounded-md border border-white/10 bg-black/20 px-3 py-2 text-sm" />
              <input type="file" required onChange={(e) => setRunbookFile(e.target.files?.[0] ?? null)} className="text-xs text-slate-400" />
              <button disabled={busy} className="rounded-md bg-cyan-500 px-3 py-2 text-sm font-medium text-slate-950 disabled:opacity-50">Upload</button>
            </form>
            <div className="max-h-48 overflow-y-auto border-b border-white/8 p-5">
              {runbooks.map((runbook) => <div key={runbook.id} className="mb-2 text-sm"><span className="text-slate-300">{runbook.title}</span><span className="ml-2 text-xs text-slate-600">{runbook.filename}</span></div>)}
              {!runbooks.length && <p className="text-sm text-slate-500">No runbooks uploaded.</p>}
            </div>
            <form onSubmit={handleSearch} className="grid gap-3 p-5">
              <h3 className="text-sm font-medium">Semantic search</h3>
              <input value={searchQuery} onChange={(e) => setSearchQuery(e.target.value)} required placeholder="Search runbooks…" className="rounded-md border border-white/10 bg-black/20 px-3 py-2 text-sm" />
              <label className="text-xs text-slate-500">Top K
                <input type="number" min={1} max={50} value={topK} onChange={(e) => setTopK(Number(e.target.value))} className="ml-2 w-16 rounded border border-white/10 bg-black/20 px-2 py-1" />
              </label>
              <button disabled={busy} className="rounded-md border border-cyan-400/30 px-3 py-2 text-sm text-cyan-300 disabled:opacity-50">Search</button>
              <div className="space-y-3">
                {searchResults.map((result, index) => (
                  <div key={`${result.runbook_title}-${index}`} className="rounded-md bg-black/20 p-3 text-xs">
                    <div className="mb-1 flex justify-between text-slate-400"><b>{result.runbook_title}</b><span>{result.similarity.toFixed(3)}</span></div>
                    <p className="text-slate-500">{result.content}</p>
                  </div>
                ))}
              </div>
            </form>
          </section>
        </div>
      </div>

      {createOpen && (
        <div className="fixed inset-0 z-30 grid place-items-center bg-black/70 p-5">
          <form onSubmit={handleCreate} className="w-full max-w-md rounded-lg border border-white/10 bg-[#11151d] p-5">
            <h2 className="text-lg font-medium">Create ticket</h2>
            <input value={ticketTitle} onChange={(e) => setTicketTitle(e.target.value)} required placeholder="Title" className="mt-5 w-full rounded-md border border-white/10 bg-black/20 px-3 py-2 text-sm" />
            <textarea value={ticketDescription} onChange={(e) => setTicketDescription(e.target.value)} placeholder="Description" rows={5} className="mt-3 w-full rounded-md border border-white/10 bg-black/20 px-3 py-2 text-sm" />
            <div className="mt-5 flex justify-end gap-2">
              <button type="button" onClick={() => setCreateOpen(false)} className="rounded-md px-3 py-2 text-sm text-slate-400">Cancel</button>
              <button disabled={busy} className="rounded-md bg-cyan-500 px-3 py-2 text-sm font-medium text-slate-950 disabled:opacity-50">Create</button>
            </div>
          </form>
        </div>
      )}

      {drawerOpen && selectedTicket && (
        <aside className="fixed inset-y-0 right-0 z-40 w-full max-w-md overflow-y-auto border-l border-white/10 bg-[#11151d] p-5 shadow-2xl">
          <div className="flex items-center justify-between"><h2 className="font-medium">Live Triage &amp; HITL</h2><button type="button" onClick={() => setDrawerOpen(false)} className="text-slate-500">Close</button></div>
          <p className="mt-1 text-sm text-slate-400">{selectedTicket.title}</p>
          {triageError && <p className="mt-3 rounded bg-red-400/10 p-2 text-sm text-red-300">{triageError}</p>}
          <ol className="mt-6 space-y-3">
            {TRIAGE_NODES.map((node) => (
              <li key={node} className="flex items-center gap-3 text-sm">
                <span className={`size-2 rounded-full ${nodes.includes(node) ? "bg-cyan-300 shadow-[0_0_8px_#67e8f9]" : "bg-slate-700"}`} />
                <span className={nodes.includes(node) ? "text-slate-200" : "text-slate-600"}>{node}</span>
              </li>
            ))}
          </ol>
          {awaitingApproval ? (
            <div className="mt-8 border-t border-white/10 pt-5">
              <p className="mb-3 text-sm font-medium text-amber-300">Paused for human approval</p>
              <textarea value={editedResolution} onChange={(e) => setEditedResolution(e.target.value)} rows={10} className="w-full rounded-md border border-amber-400/20 bg-black/20 p-3 text-sm" />
              <div className="mt-3 flex gap-2">
                <button disabled={busy} type="button" onClick={() => void decideApproval(true)} className="rounded-md bg-emerald-500 px-3 py-2 text-sm font-medium text-slate-950 disabled:opacity-50">Approve</button>
                <button disabled={busy} type="button" onClick={() => void decideApproval(false)} className="rounded-md border border-red-400/30 px-3 py-2 text-sm text-red-300 disabled:opacity-50">Reject</button>
              </div>
            </div>
          ) : (
            <button type="button" onClick={() => void startTriage(selectedTicket)} className="mt-8 rounded-md border border-cyan-400/30 px-3 py-2 text-sm text-cyan-300">Run triage again</button>
          )}
        </aside>
      )}
    </main>
  );
}
