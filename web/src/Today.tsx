import { useState, type ReactNode } from "react";
import type { Act } from "./App";
import type { JiraIssue, Loop, State } from "./api";
import { ROUTINE, ROUTINE_ITEMS, isWeekday } from "./Bell";
import { Icon } from "./icons";

type Row = { k: string; t: string; href?: string; sub?: string; ext?: boolean; tone?: string; at?: string };
const localDay = (iso?: string | null) => (iso ? new Date(iso).toLocaleDateString("en-CA") : "");
const hm = (iso?: string | null) => (iso ? new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "");
const closedWhen = (l: Loop) => ((l as any).closed_by === "owner" ? l.closed_at : l.closed_on || l.closed_at) || "";
const loopRow = (l: Loop, extra = ""): Row => ({ k: l.short_id, t: l.title || l.id, href: `/loops?s=${l.state === "closed" ? "closed" : l.state}`,
  sub: [l.when, extra].filter(Boolean).join(" · ") });
const jiraRow = (t: JiraIssue, sub: string): Row => ({ k: t.key, t: t.summary, href: t.url, ext: true, sub });

// A section folds to one line when empty; long lists show 5 until "Show all".
function Section({ title, icon, tone, rows }: { title: string; icon: string; tone: string; rows: Row[] }) {
  const [all, setAll] = useState(false);
  if (!rows.length) return null;
  const shown = all ? rows : rows.slice(0, 5);
  return (
    <div className="tsub">
      <h4><span className={`ic tone-${tone}`}><Icon name={icon} size={13} /></span>{title}<small>{rows.length}</small></h4>
      <ul className="plist">
        {shown.map((r, i) => (
          <li key={r.k + i} className={r.tone ? `t-${r.tone}` : ""}>
            {r.href ? <a href={r.href} target={r.ext ? "_blank" : undefined} rel="noopener noreferrer"><code>{r.k}</code><span>{r.t}</span></a>
              : <span className="plain"><code>{r.k}</code><span>{r.t}</span></span>}
            {r.sub && <small>{r.sub}</small>}
          </li>
        ))}
      </ul>
      {rows.length > 5 && <button className="linkbtn" onClick={() => setAll(!all)}>{all ? "Show less" : `Show all ${rows.length}`}</button>}
    </div>
  );
}

function AllClear({ names }: { names: string[] }) {
  return names.length ? <p className="allclear"><Icon name="closed" size={13} /> All clear: {names.join(" · ")}</p> : null;
}

function Ring({ pct, label }: { pct: number; label: string }) {
  const r = 18, c = 2 * Math.PI * r;
  return (
    <svg className={`ring ${pct >= 80 ? "good" : pct >= 40 ? "ok" : "low"}`} width="74" height="74" viewBox="0 0 48 48" role="img" aria-label={label}>
      <circle cx="24" cy="24" r={r} className="track" />
      <circle cx="24" cy="24" r={r} className="fill" strokeDasharray={`${(pct / 100) * c} ${c}`} transform="rotate(-90 24 24)" />
      <text x="24" y="28" textAnchor="middle">{pct}%</text>
    </svg>
  );
}

// Daily routine (Mon-Fri): two small cards; each item's button is green when done, red when not
// (filled red once its time has passed). Clicking ticks or unticks it for today.
// "Task update" is one item per task of the day: Jira tasks due today plus the ones Kavin adds. It turns green by
// itself when the task is updated in Jira today (moved to Done, or a "What have done" comment), or when ticked.
function RoutineCards({ st, act, nowHm, weekend }: { st: State; act: Act; nowHm: string; weekend: boolean }) {
  const done = st.routine_done ?? {};
  const day = st.today;
  const byKey = new Map(st.jira.issues.map((t) => [t.key, t]));
  const picked = st.routine_tasks ?? [];
  const dueToday = st.jira.issues.filter((t) => t.category !== "done" && t.due === day).map((t) => t.key);
  const dayTasks = [...new Set([...picked, ...dueToday])];
  const updatedToday = (k: string) => {
    const t = byKey.get(k);
    return !!t && (localDay(t.resolved) === day || (t.steps?.done ?? "").slice(0, 10) === day);
  };
  const taskOk = (k: string) => updatedToday(k) || !!done[`task-${k.toLowerCase()}`];
  const choices = st.jira.issues.filter((t) => t.category !== "done" && !dayTasks.includes(t.key));

  const item = (key: string, label: string, sub: string, ok: boolean, late: boolean, extra?: ReactNode) => (
    <div key={key} className="rt-line">
      <button className={`rt-item${ok ? " ok" : late ? " late" : ""}`} role="checkbox" aria-checked={ok} disabled={weekend}
        onClick={() => act("/routine/toggle", { item: key }, ok ? `${label}: not done` : `${label}: done`)}>
        <span className="dot" aria-hidden="true">{ok ? "✓" : ""}</span><span className="rt-what">{label}</span><small>{sub}</small>
      </button>{extra}
    </div>
  );

  return (
    <div className={`routine-grid${weekend ? " weekend" : ""}`}>
      {(["Stacx", "BHA"] as const).map((who) => {
        const items = ROUTINE_ITEMS.filter((r) => r.who === who);
        const fixed = items.filter((r) => r.key !== "stacx-task");
        const total = fixed.length + (who === "Stacx" ? dayTasks.length : 0);
        const n = fixed.filter((r) => done[r.key]).length + (who === "Stacx" ? dayTasks.filter(taskOk).length : 0);
        return (
          <section key={who} className="panel routine">
            <h3>{who} <small>{weekend ? "Weekend: not needed today (Monday to Friday)" : `${n} of ${total} done`}</small></h3>
            {items.map((r) => {
              if (r.key !== "stacx-task") {
                const ok = !!done[r.key], late = !weekend && !ok && !!r.time && r.time < nowHm;
                return item(r.key, r.what, ok ? `done ${done[r.key]}` : r.time ? (late ? `${r.time} · late` : r.time) : "any time", ok, late);
              }
              return (
                <div key="tasks" className="rt-tasks">
                  <div className="rt-tasks-h">Task updates <small>one per task of the day</small></div>
                  {dayTasks.map((k) => {
                    const t = byKey.get(k), ok = taskOk(k);
                    const sub = updatedToday(k) ? "updated in Jira today" : done[`task-${k.toLowerCase()}`] ? `done ${done[`task-${k.toLowerCase()}`]}` :
                      t?.due === day ? "due today" : "not updated yet";
                    return item(`task-${k.toLowerCase()}`, `${k} · ${(t?.summary ?? "").replace(/^\[[^\]]+\]\s*-?\s*/, "")}`, sub, ok, false,
                      picked.includes(k) && !weekend ? <button className="x" aria-label={`Remove ${k} from today`}
                        onClick={() => act("/routine/task", { key: k, add: "0" }, `${k} removed from today`)}>×</button> : null);
                  })}
                  {!dayTasks.length && <p className="rt-none">No task picked for today yet.</p>}
                  {!weekend && choices.length > 0 && (
                    <select className="rt-add" value="" aria-label="Add today's task"
                      onChange={(e) => e.target.value && act("/routine/task", { key: e.target.value, add: "1" }, `${e.target.value} added to today`)}>
                      <option value="">+ Add today's task…</option>
                      {choices.map((t) => <option key={t.key} value={t.key}>{t.key} · {t.summary.slice(0, 70)}</option>)}
                    </select>
                  )}
                </div>
              );
            })}
          </section>
        );
      })}
    </div>
  );
}

// Done asks once more before closing the loop (a stray click must not close it).
function DoneButton({ loop, act }: { loop: Loop; act: Act }) {
  const [sure, setSure] = useState(false);
  return sure ? (
    <span className="confirm-inline">Close {loop.short_id}?
      <button className="btn sm solid-danger" onClick={() => act("/loops/done", { id: loop.id }, `Marked ${loop.short_id} done`)}>Yes, done</button>
      <button className="btn sm" onClick={() => setSure(false)}>No</button></span>
  ) : <button className="btn sm danger" onClick={() => setSure(true)}>Done</button>;
}

export default function Today({ st, act, copy }: { st: State; act: Act; copy: (t: string) => void }) {
  const now = new Date(), day = st.today, nowHm = now.toTimeString().slice(0, 5);
  const weekday = isWeekday(now);
  const hour = now.getHours();
  const hello = hour < 12 ? "Good morning" : hour < 17 ? "Good afternoon" : "Good evening";
  const open = st.loops.filter((l) => !l.closed);

  // ---- what I need to do
  const overdue = open.filter((l) => l.state === "overdue").sort((a, b) => (a.due ?? "").localeCompare(b.due ?? ""));
  const dueToday = open.filter((l) => l.state === "today");
  const ready = open.filter((l) => l.close_msg?.trim());
  const jiraLate = st.jira.issues.filter((t) => t.category !== "done" && t.due && t.due <= day);
  const jiraTodo = st.jira.issues.filter((t) => t.category === "new" && !(t.due && t.due <= day));
  const remDue = st.reminders.filter((r) => !r.done && r.at.slice(0, 10) <= day);

  // Focus now: the three things to do first
  const focus: { kind: string; title: string; why: string; loop?: Loop; href?: string; ext?: boolean }[] = [
    ...remDue.filter((r) => r.at.slice(11) <= nowHm).map((r) => ({ kind: "Reminder", title: r.text, why: `was due ${r.at.slice(11)}` })),
    ...overdue.map((l) => ({ kind: `Loop ${l.short_id}`, title: l.title || l.id, why: l.when, loop: l })),
    ...jiraLate.map((t) => ({ kind: t.key, title: t.summary, why: t.due === day ? "due today" : `past due ${t.due}`, href: t.url, ext: true })),
    ...dueToday.map((l) => ({ kind: `Loop ${l.short_id}`, title: l.title || l.id, why: "due today", loop: l })),
  ].slice(0, 3);

  // ---- going on
  const working = st.jira.issues.filter((t) => t.category === "indeterminate");
  const loopsInProgress = open.filter((l) => /progress/i.test(l.status) && l.state !== "overdue" && l.state !== "today");
  const prs: Row[] = Object.entries(st.repos ?? {}).flatMap(([proj, r]) =>
    r.open.filter((p) => p.mine).map((p) => ({ k: `#${p.number}`, t: p.title, href: p.url, ext: true, sub: `${proj} · ${p.branch}` })));
  const pend: Row[] = (st.pending_actions ?? []).map((a) => ({ k: "Apply?", t: a.type.replace(/_/g, " "), href: `/bot?c=${a.sid}`, sub: "WA Bot change waiting" }));

  // ---- done today (with times, newest first)
  const doneRows: Row[] = [
    // when it was really closed: the dashboard's own close date, unless Kavin pressed Done here; closed_at alone is
    // only "when work asst noticed", which made a loop closed yesterday show as done today
    ...st.loops.filter((l) => l.closed && localDay(closedWhen(l)) === day)
      .map((l) => ({ ...loopRow(l, "closed"), at: closedWhen(l) })),
    ...st.jira.issues.filter((t) => localDay(t.resolved) === day && !(st.jira_cleanup_today ?? []).includes(t.key))
      .map((t) => ({ ...jiraRow(t, "Jira Done"), at: t.resolved ?? "" })),  // bulk clean-up of long-idle tasks left out
    ...Object.entries(st.repos ?? {}).flatMap(([proj, r]) => r.merged.filter((p) => p.mine && localDay(p.merged) === day)
      .map((p) => ({ k: `#${p.number}`, t: p.title, href: p.url, ext: true, sub: `${proj} · merged`, at: p.merged ?? "" }))),
    ...(["bha", "jira", "stacx"] as const).flatMap((k) => st.drafts[k].sections
      .filter((s) => s.generated && localDay(new Date(s.generated * 1000).toISOString()) === day)
      .map((s) => ({ k: k.toUpperCase(), t: s.title, href: `/${k}`, sub: "draft written", at: new Date((s.generated ?? 0) * 1000).toISOString() }))),
  ].sort((a, b) => (b.at ?? "").localeCompare(a.at ?? "")).map((r) => ({ ...r, sub: `${hm(r.at)} · ${r.sub}` }));

  // ---- timeline: routine + reminders for today
  const timeline = [
    ...(weekday ? ROUTINE : []).map(([t, who, what, k]) => ({ t, label: `${who}: ${what}`, kind: st.routine_done?.[k] ? "routine done" : "routine" })),
    ...st.reminders.filter((r) => !r.done && r.at.slice(0, 10) === day).map((r) => ({ t: r.at.slice(11), label: r.text, kind: "reminder" })),
  ].sort((a, b) => a.t.localeCompare(b.t));
  const nextIdx = timeline.findIndex((x) => x.t >= nowHm);

  const needN = overdue.length + dueToday.length + jiraLate.length + remDue.length;
  const doneN = doneRows.length;
  const pct = needN + doneN ? Math.round((doneN / (needN + doneN)) * 100) : 100;
  const ask = encodeURIComponent("Look at today: what should I do first, what is going on, and what have I done? Short plan please.");

  const doRows: [string, string, string, Row[]][] = [
    ["Loops overdue", "overdue", "red", overdue.map((l) => ({ ...loopRow(l, l.how_to_close ? `how: ${l.how_to_close.split("\n")[0].slice(0, 60)}` : ""), tone: "late" }))],
    ["Loops due today", "today", "today", dueToday.map((l) => loopRow(l))],
    ["Ready to close", "closed", "teal", ready.map((l) => loopRow(l, "attach proof, post, press Done"))],
    ["Jira due or past due", "jira", "red", jiraLate.map((t) => ({ ...jiraRow(t, t.due === day ? "due today" : `past due ${t.due}`), tone: "late" }))],
    ["Jira to start", "jira", "blue", jiraTodo.map((t) => jiraRow(t, t.status))],
    ["Reminders", "bell", "urgent", remDue.map((r) => ({ k: r.at.slice(11), t: r.text, tone: r.at.slice(0, 10) < day ? "late" : "" }))],
  ];
  const goRows: [string, string, string, Row[]][] = [
    ["Jira in progress", "jira", "urgent", working.map((t) => jiraRow(t, t.status))],
    ["Loops in progress", "loops", "teal", loopsInProgress.map((l) => loopRow(l, l.status))],
    ["My open pull requests", "external", "violet", prs],
    ["Waiting for your Apply", "edit", "blue", pend],
  ];

  return (
    <div className="page today">
      <div className="today-head">
        <Ring pct={pct} label={`${pct}% of today's list done`} />
        <div className="th-txt">
          <span className="eyebrow">About today · {now.toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" })}</span>
          <h1>{hello}, Kavin</h1>
          <p className="sub"><b>{needN}</b> need you · <b>{working.length}</b> in progress · <b>{doneN}</b> done today</p>
        </div>
        <a className="btn primary" href={`/bot?ask=${ask}`}><Icon name="slack" size={14} /> Ask WA Bot for a plan</a>
      </div>

      {weekday && <RoutineCards st={st} act={act} nowHm={nowHm} weekend={false} />}  {/* hidden on weekends */}

      <section className="panel focus">
        <h3>Focus now</h3>
        {!focus.length && <p className="allclear"><Icon name="closed" size={14} /> Nothing urgent. Pick something from "Ready to close" or "Jira to start".</p>}
        <div className="focus-grid">
          {focus.map((f, i) => (
            <div key={i} className="focus-card">
              <span className="fnum">{i + 1}</span>
              <div className="ftxt"><small>{f.kind} · {f.why}</small><b>{f.title}</b>
                {f.loop?.how_to_close && <p>{f.loop.how_to_close.split("\n")[0].slice(0, 120)}</p>}</div>
              <div className="row tight">
                {f.loop && <a className="btn sm" href={`/loops?s=${f.loop.state}`}>Open</a>}
                {f.loop?.close_msg && <button className="btn sm" onClick={() => copy(f.loop!.close_msg)}>Copy close msg</button>}
                {f.loop && <DoneButton loop={f.loop} act={act} />}
                {f.href && <a className="btn sm" href={f.href} target={f.ext ? "_blank" : undefined} rel="noopener noreferrer">Open</a>}
              </div>
            </div>
          ))}
        </div>
      </section>

      {timeline.length > 0 && (
        <section className="panel tl">
          <h3>Today's timeline</h3>
          <div className="tl-row">
            {timeline.map((x, i) => (
              <div key={i} className={`tl-item ${x.kind}${x.t < nowHm ? " past" : ""}${i === nextIdx ? " next" : ""}`}>
                {i === nextIdx && <span className="now">now</span>}
                <b>{x.t}</b><span>{x.label}</span>
              </div>
            ))}
            {nextIdx === -1 && <div className="tl-item next"><span className="now">now</span><b>{nowHm}</b><span>Day's list done</span></div>}
          </div>
        </section>
      )}

      <div className="today-grid">
        <section className="panel psec s-overdue"><h3>What's need to do</h3>
          {doRows.map(([t, i, tone, rows]) => <Section key={t} title={t} icon={i} tone={tone} rows={rows} />)}
          <AllClear names={doRows.filter(([, , , r]) => !r.length).map(([t]) => t)} />
        </section>
        <section className="panel psec s-today"><h3>What's going on</h3>
          {goRows.map(([t, i, tone, rows]) => <Section key={t} title={t} icon={i} tone={tone} rows={rows} />)}
          <AllClear names={goRows.filter(([, , , r]) => !r.length).map(([t]) => t)} />
        </section>
        <section className="panel psec s-later"><h3>What's done today</h3>
          <Section title="Done, newest first" icon="closed" tone="green" rows={doneRows} />
          {!doneRows.length && <p className="allclear">Nothing closed yet today. Closing one "Ready to close" loop is a quick win.</p>}
        </section>
      </div>
    </div>
  );
}
