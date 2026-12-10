import { useEffect, useRef, useState } from "react";
import type { Act } from "./App";
import type { State } from "./api";
import { Icon } from "./icons";

// Kavin's daily routine, Monday to Friday only (owner, 06.12.2026). time "" = any time (when a task is done).
export const ROUTINE_ITEMS: { key: string; who: "Stacx" | "BHA"; what: string; time: string }[] = [
  { key: "stacx-mrg", who: "Stacx", what: "Morning check-in", time: "10:30" },
  { key: "stacx-coord", who: "Stacx", what: "Coordination update", time: "11:00" },
  { key: "stacx-task", who: "Stacx", what: "Task update when done (daily task)", time: "" },
  { key: "stacx-eod", who: "Stacx", what: "EOD in Coordination", time: "18:00" },
  { key: "stacx-eve", who: "Stacx", what: "Evening check-in", time: "19:00" },
  { key: "bha-mrg", who: "BHA", what: "Morning check-in", time: "13:00" },
  { key: "bha-eve", who: "BHA", what: "Evening check-in", time: "20:00" },
  { key: "bha-otter-ready", who: "BHA", what: "Otter ready", time: "21:00" },
  { key: "bha-otter-submit", who: "BHA", what: "Otter submit", time: "21:30" },
];
// [time, who, what, key] for the timed items, in time order (bell and timeline)
export const ROUTINE: [string, string, string, string][] = ROUTINE_ITEMS.filter((r) => r.time)
  .map((r) => [r.time, r.who, r.what, r.key] as [string, string, string, string]).sort((a, b) => a[0].localeCompare(b[0]));
export const isWeekday = (d = new Date()) => d.getDay() >= 1 && d.getDay() <= 5;
const hm = (d: Date) => d.toTimeString().slice(0, 5);
const localIso = (d: Date) => new Date(d.getTime() - d.getTimezoneOffset() * 6e4).toISOString().slice(0, 16);

export function store(key: string, value?: string): string | null {
  try { if (value === undefined) return localStorage.getItem(key); localStorage.setItem(key, value); } catch { /* blocked storage */ }
  return null;
}

function notify(text: string) {
  try { if ("Notification" in window && Notification.permission === "granted") new Notification("work asst", { body: text, icon: "/favicon.svg" }); } catch { /* ignore */ }
}

export default function Bell({ st, act, toast }: { st: State; act: Act; toast: (t: string) => void }) {
  const [open, setOpen] = useState(false);
  const [now, setNow] = useState(new Date());
  const [text, setText] = useState("");
  const [at, setAt] = useState(() => localIso(new Date(Date.now() + 3600e3)));
  const [repeat, setRepeat] = useState(false);
  const [routineOn, setRoutineOn] = useState(() => store("wa-routine-alerts") !== "off");
  const fired = useRef<Set<string>>(new Set());
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => { const t = setInterval(() => setNow(new Date()), 20000); return () => clearInterval(t); }, []);
  useEffect(() => {  // close when clicking elsewhere
    if (!open) return;
    const off = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", off);
    return () => document.removeEventListener("mousedown", off);
  }, [open]);

  const weekday = isWeekday(now);
  const ticked = st.routine_done ?? {};
  const nowHm = hm(now), nowIso = localIso(now);
  const routine = weekday ? ROUTINE.filter(([, , , k]) => !ticked[k]) : [];  // done items: no alert, not "next"
  const nextRoutine = routine.find(([t]) => t >= nowHm);
  const dueRem = st.reminders.filter((r) => !r.done && r.at <= nowIso);
  const laterRem = st.reminders.filter((r) => !r.done && r.at > nowIso);
  const overdue = st.loops.filter((l) => l.state === "overdue"), today = st.loops.filter((l) => l.state === "today");
  const lateJira = st.jira.issues.filter((t) => t.category !== "done" && t.due && t.due < st.today);
  const pend = st.pending_actions ?? [];
  // every open reminder counts, upcoming ones too (owner's choice), plus what needs attention now
  const count = dueRem.length + laterRem.length + overdue.length + today.length + lateJira.length + pend.length;

  useEffect(() => {  // pop up reminders and routine times as they arrive while the page is open
    const hits: string[] = [];
    dueRem.forEach((r) => { const k = `r${r.id}${r.at}`; if (!fired.current.has(k)) { fired.current.add(k); hits.push(r.text); } });
    if (routineOn) routine.forEach(([t, who, what]) => {  // only items not ticked yet
      const k = `${now.toDateString()}${t}${what}`;
      if (t === nowHm && !fired.current.has(k)) { fired.current.add(k); hits.push(`${who}: ${what} (${t})`); }
    });
    hits.forEach((h) => { toast(`🔔 ${h}`); notify(h); });
  }, [nowHm, st.reminders]);  // eslint-disable-line react-hooks/exhaustive-deps

  const add = async () => {
    if (!text.trim()) return;
    await act("/reminders/add", { text, at, repeat: repeat ? "weekdays" : "none" }, "Reminder added");
    setText("");
  };
  const askNotify = () => { try { Notification.requestPermission(); } catch { /* unsupported */ } };
  const flipRoutine = () => { const v = !routineOn; setRoutineOn(v); store("wa-routine-alerts", v ? "on" : "off"); };

  return (
    <div className="bell" ref={box}>
      <button className="iconbtn" onClick={() => setOpen(!open)} aria-label={`Reminders, ${count} need attention`} aria-expanded={open}>
        <Icon name="bell" size={16} />{count > 0 && <em className="badge">{count > 99 ? "99+" : count}</em>}
      </button>
      {open && (
        <div className="bell-pop" role="dialog" aria-label="Reminders">
          <section>
            <h4>Needs attention</h4>
            {dueRem.map((r) => (
              <div key={r.id} className="bell-row due"><span>🔔 {r.text}</span><small>{r.at.slice(11)}</small>
                <button className="btn sm" onClick={() => act("/reminders/done", { id: r.id }, r.repeat === "weekdays" ? "Moved to next weekday" : "Done")}>Done</button></div>
            ))}
            {overdue.length > 0 && <a className="bell-row late" href="/loops?s=overdue" onClick={() => setOpen(false)}><span>{overdue.length} overdue loop{overdue.length > 1 ? "s" : ""}</span><small>{overdue.slice(0, 4).map((l) => l.short_id).join(", ")}</small></a>}
            {today.length > 0 && <a className="bell-row" href="/loops?s=today" onClick={() => setOpen(false)}><span>{today.length} loop{today.length > 1 ? "s" : ""} due today</span><small>{today.slice(0, 4).map((l) => l.short_id).join(", ")}</small></a>}
            {lateJira.length > 0 && <a className="bell-row late" href="/tasks?s=late" onClick={() => setOpen(false)}><span>{lateJira.length} Jira task{lateJira.length > 1 ? "s" : ""} past due</span><small>{lateJira.slice(0, 3).map((t) => t.key).join(", ")}</small></a>}
            {pend.length > 0 && <a className="bell-row" href={`/bot?c=${pend[0].sid}`} onClick={() => setOpen(false)}><span>{pend.length} WA Bot change{pend.length > 1 ? "s" : ""} waiting for Apply</span><small>open chat</small></a>}
            {!count && <p className="none">All clear.</p>}
          </section>
          <section>
            <h4>Today's routine {!weekday && <small>(weekend: none)</small>}
              <button className="linkbtn" onClick={flipRoutine}>{routineOn ? "Alerts on" : "Alerts off"}</button></h4>
            {(weekday ? ROUTINE : []).map(([t, who, what, k]) => (
              <div key={t + what} className={`bell-row rt${ticked[k] ? " past" : t < nowHm ? " late" : ""}${nextRoutine && t === nextRoutine[0] ? " next" : ""}`}>
                <small className="t">{t}</small><span><b>{who}</b> {what}</span>{ticked[k] && <small>✓ {ticked[k]}</small>}</div>
            ))}
          </section>
          <section>
            <h4>My reminders <small>{laterRem.length} upcoming</small></h4>
            {laterRem.map((r) => (
              <div key={r.id} className="bell-row"><span>{r.text}</span><small>{r.at.replace("T", " ")}{r.repeat === "weekdays" ? " · weekdays" : ""}</small>
                <button className="x" aria-label="Delete reminder" onClick={() => act("/reminders/delete", { id: r.id }, "Deleted")}>×</button></div>
            ))}
            <form className="bell-add" onSubmit={(e) => { e.preventDefault(); add(); }}>
              <input value={text} onChange={(e) => setText(e.target.value)} placeholder="Remind me to…" aria-label="Reminder text" maxLength={300} />
              <input type="datetime-local" value={at} onChange={(e) => setAt(e.target.value)} aria-label="When" />
              <label className="chk"><input type="checkbox" checked={repeat} onChange={(e) => setRepeat(e.target.checked)} /> Every weekday</label>
              <button className="btn primary sm" disabled={!text.trim()}>Add</button>
            </form>
            {"Notification" in window && Notification.permission === "default" &&
              <button className="linkbtn" onClick={askNotify}>Allow desktop notifications</button>}
          </section>
        </div>
      )}
    </div>
  );
}
