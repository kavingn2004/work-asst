import { useEffect, useRef, useState, type PointerEvent as RPointerEvent, type ReactNode } from "react";
import { errText, post, upload, type UploadedFile } from "./api";
import { store } from "./Bell";
import { Icon } from "./icons";

interface Msg { role: "user" | "bot"; text: string; at: string; steps?: string[]; actions?: string[]; error?: boolean; stopped?: boolean; files?: UploadedFile[] }
interface Action { id: string; type: string; args: Record<string, any>; why: string; status: "pending" | "applied" | "discarded" | "superseded";
  result?: { key?: string; moved_to?: string; move_error?: string; attached?: { file: string; kb: number }[]; note?: string;
    ok?: boolean; steps?: { cmd: string; exit: number; out: string }[] } }
interface Chat { id: string; title: string; updated: string; messages: Msg[]; actions: Record<string, Action>; running: boolean; live_steps: string[]; started: number | null }
interface ChatRow { id: string; title: string; updated: string }

const LABEL: Record<string, string> = {
  add_draft: "Add draft", edit_loop: "Edit loop", move_jira: "Move Jira task", create_jira: "Create Jira task", edit_jira: "Tag Jira task", comment_jira: "Add Jira comment", attach_jira: "Attach files to Jira", git: "Run git / gh", add_note: "Add note", edit_note: "Change note", add_reminder: "Add reminder", set_close_msg: "Set close msg", set_due: "Set due date", mark_done: "Mark Done", update_project: "Update project summary",
};
const IDEAS = ["What's overdue today and what do I need to close it?", "Write my BHA evening check-in for today",
  "What is blocking VFARM EDGE?", "Draft a close msg for 6K79"];

async function sendMsg(id: string | null, text: string, files: UploadedFile[] = []): Promise<string> {
  const r = await fetch("/bot/send", { method: "POST", headers: { "X-WA": "1", "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({ id: id ?? "", text, files: JSON.stringify(files) }) });
  if (!r.ok) throw new Error(errText(await r.text(), r.status));
  return (await r.json()).id;
}

// Bold, inline code, bullet lines and | tables |: enough for the bot's answers, no library.
function Rich({ text }: { text: string }) {
  const inline = (s: string): ReactNode[] => s.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).map((p, i) =>
    p.startsWith("**") ? <b key={i}>{p.slice(2, -2)}</b> : p.startsWith("`") ? <code key={i}>{p.slice(1, -1)}</code>
      : <span key={i}>{p}</span>);
  const cells = (line: string) => line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
  // Every element gets a key unique in its list (l<line> for a list, h/p<line> for lines); clashing keys made React
  // copy rows on each 1.5 s refresh, so answers showed the same line many times.
  const out: ReactNode[] = [];
  let list: ReactNode[] = [];
  let rows: string[][] = [];
  let listAt = 0, tableAt = 0;
  const flush = () => {
    if (list.length) { out.push(<ul key={`l${listAt}`}>{list}</ul>); list = []; }
    if (rows.length) {
      const [head, ...body] = rows;
      out.push(<div className="rich-table" key={`t${tableAt}`}><table>
        <thead><tr>{head.map((c, j) => <th key={j}>{inline(c)}</th>)}</tr></thead>
        <tbody>{body.map((r, k) => <tr key={k}>{r.map((c, j) => <td key={j}>{inline(c)}</td>)}</tr>)}</tbody>
      </table></div>);
      rows = [];
    }
  };
  text.split("\n").forEach((line, i) => {
    if (/^\s*\|.*\|\s*$/.test(line)) {
      if (list.length) flush();
      if (!rows.length) tableAt = i;
      if (!/^[\s|:-]+$/.test(line)) rows.push(cells(line));  // skip the |---|---| line under the header
      return;
    }
    const m = /^\s*[-*•]\s+(.*)/.exec(line);
    if (m) { if (rows.length) flush(); if (!list.length) listAt = i; list.push(<li key={`i${i}`}>{inline(m[1])}</li>); return; }
    flush();
    const h = /^#{1,4}\s+(.*)/.exec(line);
    if (h) out.push(<h4 key={`h${i}`}>{inline(h[1])}</h4>);
    else if (line.trim()) out.push(<p key={`p${i}`}>{inline(line)}</p>);
  });
  flush();
  return <div className="rich">{out}</div>;
}

const WAIT = ["Reading your question", "Looking through loops and watches", "Checking Jira tasks", "Reading project notes", "Writing the answer"];
const nice = (s: string) => s.replace(/\(.*$/, "").replace(/_/g, " ").replace(/^propose /, "proposing: ");

// "WA Bot is thinking…" with a log line that rotates through what it is doing (its real tool calls once there are any).
function Thinking({ steps, started }: { steps: string[]; started: number | null }) {
  const [tick, setTick] = useState(0);
  const [t0] = useState(() => (started ? started * 1000 : Date.now()));  // from when the bot started, not page load
  useEffect(() => { const t = setInterval(() => setTick((n) => n + 1), 1400); return () => clearInterval(t); }, []);
  const log = steps.length ? steps : WAIT;
  const line = steps.length ? log[log.length - 1 - (tick % Math.min(log.length, 3))] : log[tick % log.length];
  return (
    <div className="msg bot thinking" role="status" aria-live="polite">
      <div className="think-h"><span className="dots"><i /><i /><i /></span><b>WA Bot is thinking</b>
        <small>{Math.round((Date.now() - t0) / 1000)}s</small></div>
      <div className="ticker" key={tick}><Icon name="loops" size={12} /> {steps.length ? nice(line) : line}…</div>
      {steps.length > 0 && <small className="think-n">{steps.length} step{steps.length > 1 ? "s" : ""} so far</small>}
      <small className="think-n">Press <kbd>Esc</kbd> to stop</small>
    </div>
  );
}

function ActionCard({ a, done }: { a: Action; done: () => void }) {
  const [busy, setBusy] = useState(false);
  const [fail, setFail] = useState("");
  const once = useRef(false);  // a double click must not send Apply twice
  const decide = async (d: string) => {
    if (once.current) return;
    once.current = true;
    setBusy(true);
    setFail("");
    try { await post("/bot/action", { id: a.id, decision: d }); } catch (e) { setFail(String(e).replace(/^Error: /, "")); once.current = false; }
    setBusy(false);
    done();
    dispatchEvent(new Event("wa:reload"));  // bell and Today page update now, not at the next minute
  };
  const x = a.args;
  // the ready-to-paste text alone (no tab/title line), for drafts and other messages
  const body: string | undefined = a.type === "add_draft" ? x.body : ["set_close_msg", "comment_jira", "add_note", "edit_note"].includes(a.type) ? x.text : undefined;
  const [copied, setCopied] = useState(false);
  const copyBody = () => navigator.clipboard.writeText(body ?? "").then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500); }, () => setFail("Copy failed"));
  const preview = a.type === "add_draft" ? `${x.tab.toUpperCase()} tab · ${x.title}\n\n${x.body}`
    : a.type === "set_close_msg" ? `${x.id}\n\n${x.text}` : a.type === "set_due" ? `${x.id} → ${x.due ?? "no due date"}`
    : a.type === "move_jira" ? `${x.key}: ${x.from ?? "now"} → ${x.to}\n\nThis changes the task in Jira when you press Apply.`
    : a.type === "create_jira" ? `${x.project} · Project tag: ${x.tag ?? "—"} · Type: ${x.type ?? "—"}\n${x.summary}\nAssignee: ${x.assignee}${x.due ? ` · Due: ${x.due}` : ""}${x.status ? ` · then move to ${x.status}` : ""}${x.parent ? ` · Parent: ${x.parent}` : ""}${(x.labels ?? []).length ? ` · Labels: ${x.labels.join(", ")}` : ""}\n\n${x.description || "(no description)"}\n\nThis creates the task in Jira when you press Apply.`
    : a.type === "edit_jira" ? `${x.key}\nFrom: ${x.from}\nTo:   ${x.summary}\nAdd label: ${(x.add_labels ?? []).join(", ")}\n\nThis changes the task in Jira when you press Apply.`
    : a.type === "comment_jira" ? `${x.key} · ${({ repo: "1. Repo & branch", done: "2. What have done", git: "3. Git detail" } as Record<string, string>)[x.kind] ?? x.kind}\n\n${x.text}\n\nThis posts the comment in Jira when you press Apply.`
    : a.type === "attach_jira" ? `${x.key} · from ${x.project} / ${x.branch} @ ${x.commit.slice(0, 8)}\n\n${x.files.map((f: { path: string; name: string; kb: number }) => `${f.name} (${f.kb} KB)  ← ${f.path}`).join("\n")}\n\nThis uploads the files to the Jira task when you press Apply.`
    : a.type === "git" ? `${x.project} · in a fresh worktree at origin/${x.base}\n\n${x.steps.map((s: string) => `$ ${s}`).join("\n")}\n\nThis runs the commands (push, PRs on GitHub) when you press Apply.`
    : a.type === "add_note" ? `Notes · ${x.title}\n\n${x.text}`
    : a.type === "edit_note" ? `Notes · ${x.from_title !== x.title ? `${x.from_title || "(no name)"} → ` : ""}${x.title}\n\n${x.text}\n\nThis replaces the whole note when you press Apply.`
    : a.type === "add_reminder" ? `🔔 ${x.text}\n${x.at.replace("T", " ")}${x.repeat === "weekdays" ? " · every weekday" : ""}`
    : a.type === "mark_done" ? x.id
    : a.type === "edit_loop" ? `${x.id}\n\n${Object.entries(x.fields).map(([k, v]) => `${({ how_to_close: "How to close", about: "About", close_msg: "Close msg", due: "Due", urgent: "Urgent" } as Record<string, string>)[k] ?? k}: ${v}`).join("\n\n")}` : `${x.name}\n\n${Object.entries(x.fields).map(([k, v]) => `${k}: ${v}`).join("\n\n")}`;
  return (
    <div className={`act ${a.status}`}>
      <div className="act-h"><Icon name="edit" size={14} /><b>{LABEL[a.type] ?? a.type}</b>
        <span className={`act-s ${a.status}`}>{a.status === "pending" ? "waiting for you" : a.status === "superseded" ? "replaced by a newer version" : a.status}</span>
        {body && <button type="button" className="btn sm act-copy" onClick={copyBody} title="Copy the text, ready to paste" aria-label="Copy draft text">
          <Icon name={copied ? "closed" : "copy"} size={13} /> {copied ? "Copied" : "Copy"}</button>}</div>
      {a.why && <small className="act-why">{a.why}</small>}
      <pre>{preview}</pre>
      {a.result?.key && <small className="act-ok">Created <b>{a.result.key}</b>{a.result.moved_to ? ` · moved to ${a.result.moved_to}` : ""}{a.result.move_error ? ` · move failed: ${a.result.move_error}` : ""}</small>}
      {a.result?.note && <small className="act-ok"><a href={`/notes?n=${a.result.note}`}>Open in Notes</a></small>}
      {a.result?.steps && <pre className={`act-git ${a.result.ok ? "" : "bad"}`}>{a.result.ok ? "All steps done" : "Stopped at a failing step; the steps before it have run"}{"\n"}
        {a.result.steps.map((s) => `\n$ ${s.cmd}  → ${s.exit ? `failed (${s.exit})` : "ok"}${s.out ? `\n${s.out}` : ""}`).join("\n")}</pre>}
      {a.result?.attached && <small className="act-ok">Attached {a.result.attached.length} file{a.result.attached.length === 1 ? "" : "s"}</small>}
      {fail && <small className="act-fail">{fail}</small>}
      {a.status === "pending" && (
        <div className="row">
          <button className="btn primary sm" disabled={busy} onClick={() => decide("apply")}>{busy ? "Applying…" : "Apply"}</button>
          <button className="btn sm" disabled={busy} onClick={() => decide("discard")}>Discard</button>
        </div>
      )}
    </div>
  );
}

export default function Bot({ embedded = false, desk = false }: { embedded?: boolean; desk?: boolean }) {
  const [rows, setRows] = useState<ChatRow[]>([]);
  const [chat, setChat] = useState<Chat | null>(null);
  const [cid, setCid] = useState<string | null>(() => new URLSearchParams(location.search).get("c"));
  const [text, setText] = useState(() => new URLSearchParams(location.search).get("ask") ?? "");  // from "Ask WA Bot for a plan"
  const [err, setErr] = useState("");
  const [picked, setPicked] = useState<File[]>([]);
  const fileInput = useRef<HTMLInputElement>(null);
  const box = useRef<HTMLTextAreaElement>(null);
  const [copied, setCopied] = useState<number | null>(null);
  const [naming, setNaming] = useState<{ id: string; title: string } | null>(null);  // chat being renamed
  const end = useRef<HTMLDivElement>(null);
  // chat list: width set by dragging its edge (or arrow keys on it), and hidden/shown with the list button; both remembered
  const [listW, setListW] = useState(() => Math.min(480, Math.max(160, Number(store("wa.chatsW")) || 230)));
  const [listOn, setListOn] = useState(() => !embedded && store("wa.chatsOn") !== "0");
  useEffect(() => { store("wa.chatsW", String(listW)); }, [listW]);
  useEffect(() => { if (!embedded) store("wa.chatsOn", listOn ? "1" : "0"); }, [listOn]);  // the one-chat float view must not turn the list off for the full page
  const fit = (w: number) => setListW(Math.min(480, Math.max(160, w)));
  const drag = (e: RPointerEvent) => {
    e.preventDefault();
    const x0 = e.clientX, w0 = listW;
    const move = (ev: PointerEvent) => fit(w0 + ev.clientX - x0);
    const up = () => { removeEventListener("pointermove", move); removeEventListener("pointerup", up); document.body.classList.remove("resizing"); };
    addEventListener("pointermove", move); addEventListener("pointerup", up); document.body.classList.add("resizing");
  };

  const loadRows = () => fetch("/api/bot").then((r) => r.json()).then(setRows).catch(() => {});
  const loadChat = (id: string) => fetch(`/api/bot/${id}`).then((r) => (r.ok ? r.json() : null)).then((c) => setChat(c)).catch(() => {});
  useEffect(() => { loadRows(); }, []);
  useEffect(() => { if (cid) loadChat(cid); else setChat(null); if (!embedded) history.replaceState(null, "", cid ? `/bot?c=${cid}` : "/bot"); }, [cid]);
  useEffect(() => {  // while the bot works, follow its steps
    if (!chat?.running) return;
    const t = setInterval(() => { loadChat(chat.id); loadRows(); }, 1500);
    return () => clearInterval(t);
  }, [chat?.running, chat?.id]);
  useEffect(() => { end.current?.scrollIntoView({ block: "end" }); }, [chat?.messages.length, chat?.live_steps.length]);

  const send = async (t = text) => {
    if ((!t.trim() && !picked.length) || chat?.running) return;
    setErr("");
    try {
      const files: UploadedFile[] = picked.length ? await upload("/upload/bot", picked) : [];
      const id = await sendMsg(cid, t, files);
      setText("");
      setPicked([]);
      setCid(id);
      await loadChat(id);
      loadRows();
    } catch (e) { setErr(String(e)); }
  };
  const stop = () => { if (chat?.running) post("/bot/stop", { id: chat.id }).then(() => loadChat(chat.id)).catch((e) => setErr(String(e))); };
  useEffect(() => {  // Esc anywhere on the page stops the answer being written
    if (!chat?.running) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") { e.preventDefault(); stop(); } };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [chat?.running, chat?.id]);
  const copy = (i: number, s: string) =>
    navigator.clipboard.writeText(s).then(() => { setCopied(i); setTimeout(() => setCopied(null), 1500); }, () => setErr("Copy failed"));
  const edit = (s: string) => { setText(s); box.current?.focus(); };  // back into the box to change and send again
  const remove = async (id: string) => {
    await post("/bot/delete", { id });
    if (id === cid) setCid(null);
    loadRows();
  };

  const rename = async () => {
    if (!naming) return;
    const { id, title } = naming;
    setNaming(null);
    if (!title.trim() || title.trim() === rows.find((r) => r.id === id)?.title) return;
    try { await post("/bot/rename", { id, title }); } catch (e) { setErr(String(e)); }
    loadRows();
    if (id === cid) loadChat(id);
  };

  const composer = (
    <div className="composer-wrap">
      {picked.length > 0 && <div className="picked">{picked.map((f, i) => (
        <span key={i} className="filechip">{f.name} <small>{Math.max(1, Math.round(f.size / 1024))} KB</small>
          <button type="button" aria-label={`Remove ${f.name}`} onClick={() => setPicked(picked.filter((_, j) => j !== i))}>×</button></span>
      ))}</div>}
      <form className="composer" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <input ref={fileInput} type="file" multiple hidden accept="image/*,.pdf,.txt,.md,.csv,.json,.log,.py,.ts,.tsx,.js"
          onChange={(e) => { setPicked([...picked, ...Array.from(e.target.files ?? [])]); e.target.value = ""; }} />
        <button type="button" className="ibtn ghost" title="Attach files for WA Bot to read" aria-label="Attach files"
          onClick={() => fileInput.current?.click()} disabled={chat?.running}><Icon name="clip" size={18} /></button>
        <textarea ref={box} value={text} onChange={(e) => setText(e.target.value)} aria-label="Message WA Bot"
          rows={Math.min(8, Math.max(1, text.split("\n").length))} placeholder="Ask WA Bot anything"
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }} disabled={chat?.running} />
        {chat?.running
          ? <button type="button" className="ibtn send" title="Stop (Esc)" aria-label="Stop answer" onClick={stop}><Icon name="stop" size={14} /></button>
          : <button className="ibtn send" title="Send (Enter)" aria-label="Send" disabled={!text.trim() && !picked.length}><Icon name="up" size={18} /></button>}
      </form>
      <small className="composer-note">WA Bot only proposes changes. Nothing changes until you press Apply.</small>
    </div>
  );

  return (
    <div className="page bot">
      <div className={`bot-grid${listOn ? "" : " no-list"}`} style={listOn ? { gridTemplateColumns: `${listW}px 10px minmax(0, 1fr)` } : undefined}>
        {listOn && <aside className="chats">
          <button className="newchat" onClick={() => setCid(null)}><Icon name="edit" size={15} /> New chat</button>
          <h3>Chats</h3>
          {!rows.length && <p className="none">No chats yet.</p>}
          {rows.map((r) => (
            <div key={r.id} className={`chatrow${r.id === cid ? " on" : ""}`}>
              {naming?.id === r.id
                ? <input className="chat-name" autoFocus value={naming.title} maxLength={120} aria-label="Chat name"
                    onChange={(e) => setNaming({ id: r.id, title: e.target.value })} onBlur={rename}
                    onKeyDown={(e) => { if (e.key === "Enter") rename(); if (e.key === "Escape") { e.stopPropagation(); setNaming(null); } }} />
                : <button className="linklike" onClick={() => setCid(r.id)} onDoubleClick={() => setNaming({ id: r.id, title: r.title })}>{r.title}</button>}
              <button className="x ren" title="Rename chat" aria-label="Rename chat" onClick={() => setNaming({ id: r.id, title: r.title })}><Icon name="edit" size={13} /></button>
              <button className="x" title="Delete chat" aria-label="Delete chat" onClick={() => remove(r.id)}>×</button>
            </div>
          ))}
        </aside>}
        {listOn && <div className="list-edge" role="separator" aria-orientation="vertical" aria-label="Chat list width" tabIndex={0}
          aria-valuenow={listW} aria-valuemin={160} aria-valuemax={480} title="Drag to resize · double-click to reset"
          onPointerDown={drag} onDoubleClick={() => setListW(230)}
          onKeyDown={(e) => { if (e.key === "ArrowLeft") fit(listW - 16); if (e.key === "ArrowRight") fit(listW + 16); }} />}
        <section className={`convo${chat ? "" : " empty"}`}>
          {!embedded && <div className="convo-bar">
            <button type="button" className="ibtn ghost" onClick={() => setListOn(!listOn)} aria-expanded={listOn}
              title={listOn ? "Hide chat list" : "Show chat list"} aria-label={listOn ? "Hide chat list" : "Show chat list"}><Icon name="menu" size={18} /></button>
            {!listOn && <button type="button" className="ibtn ghost" onClick={() => setCid(null)} title="New chat" aria-label="New chat"><Icon name="edit" size={16} /></button>}
            {chat && !desk && <button type="button" className="ibtn ghost" title="Float this chat over every page" aria-label="Float this chat"
              onClick={() => { store("wa.float", chat.id); dispatchEvent(new Event("wa:float")); }}><Icon name="external" size={16} /></button>}
          </div>}
          {!chat ? (
            <div className="bot-hello">
              <h1>What can I help with?</h1>
              <p className="sub">Ask about your loops, watches, Jira tasks, projects and drafts.</p>
              {err && <div className="banner">{err}</div>}
              {composer}
              <div className="ideas">{IDEAS.map((i) => <button key={i} className="chip" onClick={() => send(i)}>{i}</button>)}</div>
            </div>
          ) : <>
          <div className="msgs"><div className="col">
            {chat.messages.map((m, i) => (
              <div key={i} className={`msg-wrap ${m.role}`}>
              <div className={`msg ${m.role}${m.error ? " err" : ""}${m.stopped ? " stopped" : ""}`}>
                {m.role === "bot" && m.steps && m.steps.length > 0 && (
                  <details className="steps"><summary>Looked up {m.steps.length} thing{m.steps.length > 1 ? "s" : ""}</summary>
                    <ol>{m.steps.map((s, j) => <li key={j}><code>{s}</code></li>)}</ol></details>
                )}
                {m.role === "bot" ? <Rich text={m.text} /> : m.text && <p>{m.text}</p>}
                {(m.files ?? []).length > 0 && <div className="msg-files">{m.files!.map((f) => (
                  <a key={f.file} href={`/files/${f.file}`} target="_blank" rel="noopener noreferrer" className="filechip">
                    {f.type.startsWith("image/") ? <img src={`/files/${f.file}`} alt={f.name} /> : <Icon name="bha" size={14} />}<span>{f.name}</span></a>
                ))}</div>}
                {(m.actions ?? []).map((aid) => chat.actions[aid] && <ActionCard key={aid} a={chat.actions[aid]} done={() => loadChat(chat.id)} />)}
              </div>
                {m.text && !m.stopped && <div className="msg-tools">
                  <button type="button" className="icon-btn" title={copied === i ? "Copied" : "Copy"} aria-label={copied === i ? "Copied" : "Copy"}
                    onClick={() => copy(i, m.text)}><Icon name={copied === i ? "closed" : "copy"} size={14} /></button>
                  {m.role === "user" && <button type="button" className="icon-btn" disabled={chat.running} aria-label="Edit question"
                    title="Edit: put this question back in the box to change and send again" onClick={() => edit(m.text)}><Icon name="edit" size={14} /></button>}
                </div>}
              </div>
            ))}
            {chat.running && <Thinking steps={chat.live_steps} started={chat.started} />}
            <div ref={end} />
          </div></div>
          {err && <div className="banner">{err}</div>}
          {composer}
          </>}
        </section>
      </div>
    </div>
  );
}
