import { useEffect, useRef, useState } from "react";
import type { Note, State } from "./api";
import { Icon } from "./icons";

// Notes page: a list on the left, a plain text page on the right, like a .txt file. Saves itself while you type.
// the note's own name, else its first line
const title = (t: string, name = "") => name.trim() || t.split("\n").find((l) => l.trim())?.trim().slice(0, 80) || "Untitled note";

async function saveNote(text: string, id: string, title: string): Promise<Note> {
  const r = await fetch("/notes/save", { method: "POST", headers: { "X-WA": "1", "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({ text, id, title }) });
  if (!r.ok) throw new Error((await r.text()).slice(0, 200) || `HTTP ${r.status}`);
  return r.json();
}

export default function Notes({ st, copy, confirm }: { st: State; copy: (t: string) => void; confirm: (msg: string, ok: string, run: () => void) => void }) {
  const [list, setList] = useState<Note[]>(() => st.notes ?? [])  // already in the owner's order (server);
  const [cur, setCur] = useState<string>(() => new URLSearchParams(location.search).get("n") ?? (st.notes?.[0]?.id ?? ""));
  const [text, setText] = useState(() => list.find((n) => n.id === cur)?.text ?? "");
  const [name, setName] = useState(() => list.find((n) => n.id === cur)?.title ?? "");
  const nameRef = useRef(name);
  const [status, setStatus] = useState("");
  const [q, setQ] = useState("");
  const idRef = useRef(cur);            // id of the open note ("" = new, not saved yet)
  const dirty = useRef(false);
  const timer = useRef<number>();
  const chain = useRef<Promise<unknown>>(Promise.resolve());  // one save at a time, so a new note gets one id
  const area = useRef<HTMLTextAreaElement>(null);

  const flush = () => {
    clearTimeout(timer.current);
    if (!dirty.current) return chain.current;
    dirty.current = false;
    const body = area.current?.value ?? "";
    chain.current = chain.current.then(async () => {
      if (!idRef.current && !body.trim() && !nameRef.current.trim()) return;  // an untouched new note is not kept
      setStatus("Saving…");
      try {
        const n = await saveNote(body, idRef.current, nameRef.current);
        idRef.current = n.id;
        setCur((c) => (c === "" ? n.id : c));
        setList((l) => (l.some((x) => x.id === n.id) ? l.map((x) => (x.id === n.id ? n : x)) : [n, ...l]));  // keep its place; new on top
        setStatus(`Saved ${n.updated.slice(11)}`);
      } catch (e) { dirty.current = true; setStatus(`Not saved: ${String(e).replace(/^Error: /, "")}`); }
    });
    return chain.current;
  };

  useEffect(() => { history.replaceState(null, "", cur ? `/notes?n=${cur}` : "/notes"); }, [cur]);
  useEffect(() => {  // save before the tab is left, hidden or closed
    const away = () => { flush(); };
    addEventListener("blur", away); addEventListener("beforeunload", away);
    return () => { away(); removeEventListener("blur", away); removeEventListener("beforeunload", away); };
  }, []);  // eslint-disable-line react-hooks/exhaustive-deps

  const rename = (v: string) => { setName(v); nameRef.current = v; type(text); };
  const type = (v: string) => {
    setText(v); dirty.current = true; setStatus("Editing…");
    clearTimeout(timer.current); timer.current = window.setTimeout(flush, 700);
  };
  const open = async (id: string) => {
    await flush();
    const n = list.find((x) => x.id === id);
    idRef.current = id; setCur(id); setText(n?.text ?? ""); setName(n?.title ?? ""); nameRef.current = n?.title ?? ""; setStatus("");
    setTimeout(() => area.current?.focus());
  };
  const create = async () => { await open(""); };
  const remove = () => {
    if (!idRef.current) { setText(""); setName(""); nameRef.current = ""; dirty.current = false; return; }
    confirm(`Delete "${title(text, name)}"? This cannot be undone.`, "Delete", drop);
  };
  const drop = async () => {
    clearTimeout(timer.current); dirty.current = false; await chain.current;
    const id = idRef.current;
    await fetch("/notes/delete", { method: "POST", headers: { "X-WA": "1", "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ id }) });
    const rest = list.filter((n) => n.id !== id);
    setList(rest);
    idRef.current = rest[0]?.id ?? ""; setCur(idRef.current); setText(rest[0]?.text ?? ""); setName(rest[0]?.title ?? ""); nameRef.current = rest[0]?.title ?? ""; setStatus("Deleted");
  };
  const move = async (way: "up" | "down") => {
    await flush();
    try {
      const r = await fetch("/notes/move", { method: "POST", headers: { "X-WA": "1", "Content-Type": "application/x-www-form-urlencoded" },
        body: new URLSearchParams({ id: idRef.current, way }) });
      if (!r.ok) throw new Error((await r.text()).slice(0, 200) || `HTTP ${r.status}`);
      const order: string[] = await r.json();
      setList((l) => order.map((id) => l.find((n) => n.id === id)).filter((n): n is Note => !!n));
    } catch (e) { setStatus(`Not moved: ${String(e).replace(/^Error: /, "")}`); }
  };
  const at = list.findIndex((n) => n.id === cur);
  const download = () => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
    a.download = `${title(text, name).replace(/[^\w\- ]+/g, "").trim().slice(0, 40) || "note"}.txt`;
    a.click(); URL.revokeObjectURL(a.href);
  };

  const shown = list.filter((n) => !q || n.text.toLowerCase().includes(q.toLowerCase()));
  const words = text.trim() ? text.trim().split(/\s+/).length : 0;

  return (
    <div className="page notes-page">
      <div className="head"><div><span className="eyebrow">Saved on this computer</span><h1>Notes</h1>
        <p className="sub">Write anything. It saves by itself while you type. Give it a name, or the first line is used.</p></div>
        <button className="btn" onClick={create}><Icon name="plus" size={14} /> New note</button></div>
      <div className="notes-grid">
        <aside className="panel notes-list">
          <input className="notes-q" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search notes" aria-label="Search notes" />
          {cur === "" && <div className="note-item on"><b>{title(text, name)}</b><small>new</small></div>}
          {shown.map((n) => (
            <button key={n.id} className={`note-item${n.id === cur ? " on" : ""}`} onClick={() => open(n.id)}>
              <b>{n.id === cur ? title(text, name) : title(n.text, n.title)}</b><small>{n.updated}</small>
            </button>
          ))}
          {!list.length && cur !== "" && <p className="none">No notes yet.</p>}
        </aside>
        <section className="panel note-sheet">
          <div className="note-bar">
            <small>{status || (cur ? list.find((n) => n.id === cur)?.updated : "New note")} · {words} words · {text.length} chars</small>
            <span className="spacer" />
            <button className="icon-btn" title="Move up" aria-label="Move note up" onClick={() => move("up")} disabled={at <= 0}><Icon name="up" size={15} /></button>
            <button className="icon-btn" title="Move down" aria-label="Move note down" onClick={() => move("down")} disabled={at < 0 || at >= list.length - 1}><Icon name="down" size={15} /></button>
            <button className="icon-btn" title="Copy all" aria-label="Copy note" onClick={() => copy(text)} disabled={!text}><Icon name="copy" size={15} /></button>
            <button className="icon-btn" title="Download as .txt" aria-label="Download as text file" onClick={download} disabled={!text}><Icon name="external" size={15} /></button>
            <button className="icon-btn del" title="Delete note" aria-label="Delete note" onClick={remove}><Icon name="trash" size={15} /></button>
          </div>
          <input className="note-name" value={name} onChange={(e) => rename(e.target.value)} onBlur={() => flush()} maxLength={120}
            placeholder={`Name this note (else: ${title(text)})`} aria-label="Note name"
            onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); area.current?.focus(); } }} />
          <textarea ref={area} className="note-text" value={text} onChange={(e) => type(e.target.value)} onBlur={() => flush()}
            placeholder="Start writing…" aria-label="Note" spellCheck autoFocus
            onKeyDown={(e) => { if (e.key === "s" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); flush(); } }} />
        </section>
      </div>
    </div>
  );
}
