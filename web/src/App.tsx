import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from "react";
import { DRAFT_KEYS, getState, post, upload, type DraftKey, type JiraIssue, type Loop, type LoopState, type State } from "./api";
import { Icon } from "./icons";
import Bot from "./Bot";
import Bell from "./Bell";
import Notes from "./Notes";
import Today from "./Today";
import FloatChat from "./FloatChat";

// Project pages are "p-<slug>" at /<slug>; the projects come from the server (WA_REPOS in .env).
type Route = "home" | DraftKey | "loops" | "tasks" | `p-${string}` | "bot" | "today" | "notes";
const ROUTES: Route[] = ["home", ...DRAFT_KEYS, "loops", "tasks", "bot", "today", "notes"];
const slug = (name: string) => name.toLowerCase().split(/\s+/).join("-");
const SHORT: Record<DraftKey, string> = { bha: "BHA", jira: "Jira", stacx: "Stacx" };
const STATES: LoopState[] = ["overdue", "today", "urgent", "later", "closed"];
const LABEL: Record<LoopState, string> = { overdue: "Overdue", today: "Today", urgent: "Urgent", later: "Later", closed: "Done" };
const NOTE: Record<LoopState, string> = {
  overdue: "past their due date", today: "due today", urgent: "due tomorrow or marked urgent",
  later: "due later", closed: "done and kept",
};

// Ready to close: still open, and the close msg is written.
const isReady = (l: Loop) => !l.closed && !!l.close_msg.trim();

// Plain addresses: /bha, /loops?s=all, /tasks, /vfarm … (no #). Project pages use friendly names.
const PATH_OF: Record<string, string> = { home: "/" };
const pathOf = (r: string) => PATH_OF[r] ?? `/${r.startsWith("p-") ? r.slice(2) : r}`;
const ROUTE_OF: Record<string, Route> = Object.fromEntries(ROUTES.map((r) => [pathOf(r), r]));
const routeFromPath = (): Route => {
  const p = location.pathname.replace(/\/+$/, "") || "/";
  return ROUTE_OF[p] ?? (/^\/[a-z0-9-]+$/.test(p) ? `p-${p.slice(1)}` : "home");  // the server only serves known project paths
};
const query = (k: string) => new URLSearchParams(location.search).get(k);
// Move inside the page without a reload; listeners re-read location.
function navigate(to: string) {
  history.pushState(null, "", to);
  dispatchEvent(new Event("wa:nav"));
}
// Old links like /#/loops?s=all still work: turned into /loops?s=all once, on load.
if (location.hash.startsWith("#/")) {
  const [r, q] = location.hash.slice(2).split("?");
  history.replaceState(null, "", pathOf(r) + (q ? `?${q}` : ""));
}

function store(key: string, value?: string): string | null {
  try {
    if (value === undefined) return localStorage.getItem(key);
    localStorage.setItem(key, value);
  } catch { /* private window or blocked storage: page still works */ }
  return null;
}

// Accepts ISO text (pull times) or epoch seconds (draft generated times).
function fmtTime(v: string | number | null | undefined): string {
  if (!v) return "";
  const d = new Date(typeof v === "number" ? v * 1000 : v);
  if (isNaN(+d)) return "";
  const same = d.toDateString() === new Date().toDateString();
  const t = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return same ? t : `${d.toLocaleDateString([], { day: "numeric", month: "short" })} ${t}`;
}

// LOOP-/DW-<ms since 1970>-XXXX: the id holds the exact moment it was opened.
function openedAt(l: Loop): Date | null {
  const m = /^(?:LOOP|DW)-(\d{13})-/.exec(l.id);
  const d = m ? new Date(Number(m[1])) : l.raised ? new Date(l.raised) : null;
  return d && !isNaN(+d) ? d : null;
}
const fmtStamp = (d: Date) =>
  `${d.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short", year: d.getFullYear() === new Date().getFullYear() ? undefined : "numeric" })}, ${d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`;

const fmtDue = (due: string) =>
  new Date(due + "T00:00").toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" });

export default function App() {
  const [st, setSt] = useState<State | null>(null);
  const [err, setErr] = useState("");
  const [route, setRoute] = useState<Route>(routeFromPath);
  const [theme, setTheme] = useState(() => store("wa-theme") ?? "");
  const [toast, setToast] = useState("");
  const [ask, setAsk] = useState<{ msg: string; ok: string; run: () => void } | null>(null);
  const [menu, setMenu] = useState(false);
  const [draftsOpen, setDraftsOpen] = useState(true);

  const load = useCallback(() => getState().then((s) => { useProjects(s); setSt(s); setErr(""); }, (e) => setErr(String(e))), []);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    const on = () => { setRoute(routeFromPath()); setMenu(false); scrollTo(0, 0); };
    addEventListener("wa:nav", on);
    addEventListener("popstate", on);
    // Same-page links (href="/…") move without a reload.
    const click = (e: MouseEvent) => {
      const a = (e.target as HTMLElement).closest?.("a");
      const href = a?.getAttribute("href");
      if (!a || !href || !href.startsWith("/") || href.startsWith("//") || href.startsWith("/api/") || a.target
          || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      e.preventDefault();
      navigate(href);
    };
    document.addEventListener("click", click);
    const onFocus = () => {
      load();
      // A rebuilt page has a new script name; reload so an open tab never runs old code.
      const mine = document.querySelector<HTMLScriptElement>("script[src*='/assets/']")?.getAttribute("src");
      fetch("/", { cache: "no-store" }).then((r) => r.text())
        .then((h) => { if (mine && !h.includes(mine)) location.reload(); }).catch(() => {});
    };
    addEventListener("focus", onFocus);  // drafts are written by other tools; refresh on return
    addEventListener("wa:reload", load);  // a page part changed data (e.g. WA Bot Apply)
    const tick = setInterval(onFocus, 60000);  // also while the tab stays in front
    return () => { removeEventListener("wa:nav", on); removeEventListener("popstate", on); document.removeEventListener("click", click);
      removeEventListener("focus", onFocus); removeEventListener("wa:reload", load); clearInterval(tick); };
  }, [load]);
  useEffect(() => {
    if (theme) document.documentElement.dataset.theme = theme;
    else delete document.documentElement.dataset.theme;
  }, [theme]);
  useEffect(() => { if (!toast) return; const t = setTimeout(() => setToast(""), 1500); return () => clearTimeout(t); }, [toast]);

  const dark = theme ? theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  const flipTheme = () => { const t = dark ? "light" : "dark"; setTheme(t); store("wa-theme", t); };

  const act = async (path: string, form: Record<string, string>, msg?: string) => {
    try { if (path) await post(path, form); if (msg) setToast(msg); } catch (e) { setToast(String(e)); }  // "" = just refresh
    await load();
  };
  const copy = (text: string) =>
    navigator.clipboard.writeText(text).then(() => setToast("Copied"), () => setToast("Copy failed"));
  const confirm = (msg: string, ok: string, run: () => void) => setAsk({ msg, ok, run });

  const open = st ? st.loops.filter((l) => !l.closed) : [];
  const counts = useMemo(() => {
    const c = { overdue: 0, today: 0, urgent: 0, later: 0, closed: 0 } as Record<LoopState, number>;
    st?.loops.forEach((l) => c[l.state]++);
    return c;
  }, [st]);

  return (
    <div className="app">
      <aside className={`side${menu ? " open" : ""}`}>
        <div className="brand"><span className="logo">wa</span><b>work asst</b>
          <button className="iconbtn only-m" onClick={() => setMenu(false)} aria-label="Close menu">×</button></div>
        <Nav to="home" icon="home" cur={route}>Home</Nav>
        <Nav to="bot" icon="slack" cur={route}>WA Bot</Nav>
        <button className={`nav parent${DRAFT_KEYS.includes(route as DraftKey) ? " in" : ""}`} aria-expanded={draftsOpen}
          onClick={() => setDraftsOpen(!draftsOpen)}>
          <Icon name="bha" size={16} /><span>Drafts</span>
          <em>{st ? DRAFT_KEYS.reduce((a, k) => a + st.drafts[k].sections.length, 0) : ""}</em>
          <i className={`caret${draftsOpen ? " up" : ""}`}><Icon name="chevron" size={14} /></i>
        </button>
        {draftsOpen && <div className="subnav">{DRAFT_KEYS.map((k) => (
          <Nav key={k} to={k} icon={k} cur={route} n={st?.drafts[k].sections.length}>{SHORT[k]}</Nav>
        ))}</div>}
        <div className="grp">Records</div>
        <Nav to="loops" icon="loops" cur={route} n={open.length} hot={counts.overdue > 0}>Loops &amp; watches</Nav>
        <Nav to="tasks" icon="jira" cur={route} n={st?.jira.issues.filter((i) => i.category !== "done").length}>Jira tasks</Nav>
        <div className="grp">Projects</div>
        {Object.keys(st?.projects ?? {}).map((n, i) => (
          <Nav key={n} to={`p-${slug(n)}`} icon={["later", "stacx", "search"][i % 3]} cur={route}>{n}</Nav>))}
        <div className="me"><span className="av">K</span><div><b>Kavin</b><small>Local · nothing is sent</small></div></div>
      </aside>
      {menu && <div className="scrim" onClick={() => setMenu(false)} />}

      <main className="main">
        <div className="topbar">
          <button className="iconbtn only-m" onClick={() => setMenu(true)} aria-label="Open menu"><Icon name="menu" /></button>
          <span className="spacer" />
          <a className={`iconbtn${route === "notes" ? " on" : ""}`} href="/notes" aria-label="Notes" title="Notes"><Icon name="note" size={16} /></a>
          {st && <Bell st={st} act={act} toast={setToast} />}
          <DeskToggle toast={setToast} />
          <Clock />
          <button className="iconbtn" onClick={flipTheme} aria-label={dark ? "Light mode" : "Dark mode"}>
            <Icon name={dark ? "sun" : "moon"} size={16} /></button>
        </div>
        {err && <div className="banner">Could not load data: {err} <button className="btn" onClick={load}>Retry</button></div>}
        {!st ? <div className="empty">Loading…</div>
          : route === "home" ? <Home st={st} open={open} counts={counts} />
          : route === "loops" ? <Loops st={st} counts={counts} act={act} copy={copy} confirm={confirm} />
          : route === "tasks" ? <Tasks st={st} act={act} />
          : route === "bot" ? <Bot />
          : route === "notes" ? <Notes st={st} copy={copy} confirm={confirm} />
          : route === "today" ? <Today st={st} act={act} copy={copy} />
          : route.startsWith("p-") ? ((name) => name ? <Project key={route} name={name} st={st} act={act} />
            : <div className="empty">No project at this address.</div>)(Object.keys(st.projects).find((n) => `p-${slug(n)}` === route))
          : <Drafts k={route as DraftKey} st={st} act={act} copy={copy} confirm={confirm} />}
      </main>

      <FloatChat />
      <div className={`toast${toast ? " show" : ""}`} role="status">{toast}</div>
      {ask && (
        <div className="ov" role="dialog" aria-modal="true" onClick={(e) => e.target === e.currentTarget && setAsk(null)}
          onKeyDown={(e) => e.key === "Escape" && setAsk(null)}>
          <div className="dlg"><h3>Are you sure?</h3><p>{ask.msg}</p>
            <div className="row end">
              <button className="btn" autoFocus onClick={() => setAsk(null)}>Cancel</button>
              <button className="btn danger-solid" onClick={() => { ask.run(); setAsk(null); }}>{ask.ok}</button>
            </div></div>
        </div>
      )}
    </div>
  );
}

function Nav({ to, icon, cur, n, hot, children }: { to: Route; icon: string; cur: Route; n?: number; hot?: boolean; children: ReactNode }) {
  return (
    <a href={pathOf(to)} className={`nav${cur === to ? " on" : ""}`}>
      <Icon name={icon} size={16} /><span>{children}</span>
      {n !== undefined && <em className={hot ? "hot" : ""}>{n}</em>}
    </a>
  );
}

function Clock() {
  const [now, setNow] = useState(new Date());
  useEffect(() => { const t = setInterval(() => setNow(new Date()), 30000); return () => clearInterval(t); }, []);
  return (
    <span className="clock"><Icon name="calendar" size={14} />
      {now.toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" })}
      <b>{now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</b></span>
  );
}

/* ---------------- Home ---------------- */

function Home({ st, open, counts }: { st: State; open: Loop[]; counts: Record<LoopState, number> }) {
  const h = new Date().getHours();
  const hello = h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";
  const drafts = DRAFT_KEYS.reduce((a, k) => a + st.drafts[k].sections.length, 0);
  const week = Array.from({ length: 7 }, (_, i) => {
    const d = new Date(st.today + "T00:00");
    d.setDate(d.getDate() + i);
    const iso = d.toLocaleDateString("en-CA");
    return { label: d.toLocaleDateString([], { weekday: "narrow" }), n: open.filter((l) => l.due === iso).length };
  });
  const dueWeek = week.reduce((a, d) => a + d.n, 0);
  const max = Math.max(1, ...week.map((d) => d.n));
  const total = st.loops.length || 1;
  const pct = Math.round((counts.closed / total) * 100);
  const first = (s: LoopState) => st.loops.find((l) => l.state === s);

  return (
    <div className="page">
      <h1 className="hello">{hello}, Kavin</h1>
      <p className="sub">Here is what is waiting across your drafts, loops and watches.</p>

      <div className="split">
        <section className="hero">
          <div className="hero-txt">
            <span className="eyebrow">Today summary</span>
            <h2>Your work,<br />in one window.</h2>
            <p>{open.length} loops open, {counts.overdue} overdue and {counts.today} due today. {drafts} drafts ready to paste.</p>
            <a className="btn round" href="/today">About today</a>
          </div>
          <div className="hero-art" aria-hidden="true">
            <div className="orb"><span className="logo big">wa</span></div>
            <Float cls="f1" icon="bha" tone="brown" label="Drafts ready" n={drafts} />
            <Float cls="f2" icon="loops" tone="teal" label="Open loops" n={open.length} />
            <Float cls="f3" icon="overdue" tone="red" label="Overdue" n={counts.overdue} />
          </div>
        </section>

        <section className="panel">
          <h3>Quick actions</h3>
          <Quick href="/loops" icon="loops" tone="teal" t="Open loops" s="Close, edit or add a loop" />
          <Quick href="/loops?s=ready" icon="closed" tone="teal" t="Ready to close" s={`${st.loops.filter(isReady).length} with a close msg written`} />
          <Quick href="/loops?s=overdue" icon="overdue" tone="red" t="Overdue" s={`${counts.overdue} past due date`} />
          <Quick href="/bha" icon="bha" tone="green" t="BHA drafts" s={`${st.drafts.bha.sections.length} ready to paste`} />
        </section>
      </div>

      <Score st={st} />

      <div className="split">
        <section className="panel">
          <div className="panel-h"><h3>Your work</h3><small>{DRAFT_KEYS.length + STATES.length} sections</small></div>
          <div className="tiles">
            {DRAFT_KEYS.map((k) => {
              const d = st.drafts[k];
              return <Tile key={k} href={`/${k}`} icon={k} tone={k === "bha" ? "green" : k === "jira" ? "blue" : "violet"}
                name={d.title} n={d.sections.length} unit="drafts ready"
                note={d.sections[0] ? `Newest: ${d.sections[0].title}` : "Nothing waiting."} />;
            })}
            {STATES.map((s) => (
              <Tile key={s} href={`/loops?s=${s}`} icon={s} tone={s} name={LABEL[s]} n={counts[s]} unit={NOTE[s]}
                note={first(s) ? `${first(s)!.short_id} · ${first(s)!.title}` : "None."} />
            ))}
          </div>
        </section>

        <section className="panel">
          <div className="panel-h"><h3>This week</h3><a href="/loops">View loops</a></div>
          <div className="stat">
            <span className="ic tone-later"><Icon name="calendar" size={16} /></span>
            <div><small>Loops due in 7 days</small><b>{dueWeek}</b></div>
            <div className="bars">{week.map((d, i) => (
              <span key={i} title={`${d.n} due`}><i style={{ height: `${8 + (d.n / max) * 36}px` }} className={d.n ? "" : "z"} />{d.label}</span>
            ))}</div>
          </div>
          <div className="stat">
            <span className="ic tone-closed"><Icon name="closed" size={16} /></span>
            <div><small>Done, of all tracked</small><b>{counts.closed}<span className="of"> of {st.loops.length}</span></b></div>
            <Ring pct={pct} />
          </div>
          <div className="stat">
            <span className="ic tone-teal"><Icon name="pulse" size={16} /></span>
            <div><small>Dashboard pull</small><b className="sm">{pullText(st)}</b></div>
          </div>
        </section>
      </div>
    </div>
  );
}

// One score out of 100 for all my work: the plain average of four parts, each shown with what it counts.
function Score({ st }: { st: State }) {
  const now = +new Date(), week = 7 * 864e5;
  const loops = st.loops.filter((l) => l.kind === "loop"), watches = st.loops.filter((l) => l.kind === "watch");
  const open = loops.filter((l) => !l.closed);
  const pct = (n: number, of: number) => (of ? Math.round((n / of) * 100) : 100);
  const when = (l: Loop) => +new Date(l.closed_on || l.closed_at || 0);
  const openedWeek = st.loops.filter((l) => { const o = openedAt(l); return o && now - +o < week; }).length;
  const closedWeek = st.loops.filter((l) => l.closed && now - when(l) < week).length;
  const parts = [
    { t: "Loops closed", v: pct(loops.length - open.length, loops.length), d: `${loops.length - open.length} of ${loops.length} loops`, href: "/loops?s=closed&k=loop" },
    { t: "Open loops on time", v: pct(open.filter((l) => l.state !== "overdue").length, open.length), d: `${open.filter((l) => l.state === "overdue").length} of ${open.length} open are overdue`, href: "/loops?s=overdue" },
    { t: "Watches answered", v: pct(watches.filter((w) => w.closed).length, watches.length), d: `${watches.filter((w) => w.closed).length} of ${watches.length} watches`, href: "/loops?s=total&k=watch" },
    { t: "Kept up this week", v: Math.min(100, pct(closedWeek, openedWeek)), d: `${closedWeek} closed, ${openedWeek} opened in 7 days`, href: "/loops?s=closed" },
  ];
  const tasks = st.jira.issues;
  if (tasks.length) {
    const todayIso = st.today, openT = tasks.filter((t) => t.category !== "done");
    const late = openT.filter((t) => t.due && t.due < todayIso).length;
    parts.push(
      { t: "Jira tasks done", v: pct(tasks.length - openT.length, tasks.length), d: `${tasks.length - openT.length} of ${tasks.length} tasks`, href: "/tasks?s=done" },
      { t: "Jira tasks on time", v: pct(openT.length - late, openT.length), d: `${late} of ${openT.length} open are past due`, href: "/tasks?s=late" },
    );
  }
  const score = Math.round(parts.reduce((a, p) => a + p.v, 0) / parts.length);
  const tone = score >= 80 ? "good" : score >= 60 ? "ok" : "low";
  return (
    <section className="panel score">
      <div className="score-big">
        <Ring pct={score} size={92} cls={tone} label={`${score}`} />
        <div><h3>Work score</h3><small>{tone === "good" ? "On top of it" : tone === "ok" ? "Getting there" : "Needs attention"} · average of {parts.length} parts</small></div>
      </div>
      <div className="score-parts">
        {parts.map((p) => (
          <a key={p.t} className="part" href={p.href}>
            <div className="part-h"><span>{p.t}</span><b>{p.v}%</b></div>
            <div className="bar"><i style={{ width: `${p.v}%` }} className={p.v >= 80 ? "good" : p.v >= 60 ? "ok" : "low"} /></div>
            <small>{p.d}</small>
          </a>
        ))}
      </div>
    </section>
  );
}

function pullText(st: State) {
  const p = st.last_pull;
  if (!p) return "Not pulled yet";
  return p.ok ? `${fmtTime(p.at)} · ${p.loops ?? 0} loops, ${p.watches ?? 0} watches` : `Failed: ${p.reason ?? ""}`;
}

function Float({ cls, icon, tone, label, n }: { cls: string; icon: string; tone: string; label: string; n: number }) {
  return <div className={`float ${cls}`}><span className={`ic tone-${tone}`}><Icon name={icon} size={14} /></span><div><small>{label}</small><b>{n}</b></div></div>;
}

function Quick({ href, icon, tone, t, s }: { href: string; icon: string; tone: string; t: string; s: string }) {
  return (
    <a className="quick" href={href}><span className={`ic lg tone-${tone}`}><Icon name={icon} /></span>
      <div><b>{t}</b><small>{s}</small></div><Icon name="chevron" size={16} /></a>
  );
}

function Tile({ href, icon, tone, name, n, unit, note }: { href: string; icon: string; tone: string; name: string; n: number; unit: string; note: string }) {
  return (
    <a className="tile" href={href}>
      <div className="tile-h"><span className={`ic tone-${tone}`}><Icon name={icon} size={14} /></span>{name}</div>
      <div className="big">{n}</div><small>{unit}</small>
      <p className={`note dot-${tone}`}>{note}</p>
    </a>
  );
}

function Ring({ pct, size = 48, cls = "", label }: { pct: number; size?: number; cls?: string; label?: string }) {
  const r = 18, c = 2 * Math.PI * r;
  return (
    <svg className={`ring ${cls}`} width={size} height={size} viewBox="0 0 48 48" role="img" aria-label={`${pct}%`}>
      <circle cx="24" cy="24" r={r} className="track" />
      <circle cx="24" cy="24" r={r} className="fill" strokeDasharray={`${(pct / 100) * c} ${c}`} transform="rotate(-90 24 24)" />
      <text x="24" y="28" textAnchor="middle">{label ?? `${pct}%`}</text>
    </svg>
  );
}

/* ---------------- Jira tasks ---------------- */

// All tasks sit in one Jira project (BHA), so the tab comes from words in the title, labels and parent epic:
// WA_PROJECT_WORDS in .env, checked in order, first match wins. Set from the server on every load.
let PROJECTS: string[] = [];
let WORDS: [string, RegExp][] = [];
function useProjects(s: State) {
  WORDS = Object.entries(s.project_words ?? {}).map(([n, re]) => [n, new RegExp(re, "i")]);
  PROJECTS = [...new Set([...Object.keys(s.projects), ...WORDS.map(([n]) => n)])];
}
function projectOf(t: JiraIssue): string {
  return projectOfText(`${t.summary} ${t.parent ?? ""} ${(t.labels ?? []).join(" ")}`);
}
function projectOfText(text: string): string {
  return WORDS.find(([, re]) => re.test(text))?.[0] ?? "Other";
}

// The three Jira comments a task needs (any order). Only for VFARM, VFARM EDGE, RAG and Other:
// CRM tasks take any comments and show nothing; Physical tasks need none (owner's rule, 06.12.2026).
const STEP_LABEL: [keyof NonNullable<JiraIssue["steps"]>, string][] = [["repo", "Repo & branch"], ["done", "What have done"], ["git", "Git detail"]];
const isPhysical = (t: JiraIssue) => (t.types ?? []).includes("physical");
const isCRM = (t: JiraIssue) => projectOf(t) === "CRM" || (t.labels ?? []).includes("crm");
const noComments = (t: JiraIssue) => isPhysical(t) || isCRM(t);
const stepsDone = (t: JiraIssue) => STEP_LABEL.filter(([k]) => t.steps?.[k]).length;
const readyToMove = (t: JiraIssue) => t.category !== "done" && !noComments(t) && stepsDone(t) === 3;

function Steps({ t }: { t: JiraIssue }) {
  if (t.category === "done") return null;
  if (isCRM(t) && !isPhysical(t)) return (t.types ?? []).length ? null : <div className="steps-row"><span className="step warn">no type label</span></div>;
  if (noComments(t)) return <div className="steps-row"><span className="step na">Physical task: no comments needed</span>
    {!(t.types ?? []).length && <span className="step warn">no type label</span>}</div>;
  return (
    <div className="steps-row">
      {STEP_LABEL.map(([k, label], i) => (
        <span key={k} className={`step${t.steps?.[k] ? " ok" : ""}`} title={t.steps?.[k] ? `comment from ${t.steps[k]}` : "comment missing"}>
          {t.steps?.[k] ? "✓" : i + 1} {label}</span>
      ))}
      {readyToMove(t) ? <span className="step ready">Ready to move</span>
        : <span className="step-n">{stepsDone(t)} of 3</span>}
      {!(t.types ?? []).length && <span className="step warn">no type label</span>}
    </div>
  );
}

const TCHIPS: [string, string][] = [["open", "Open"], ["new", "To Do"], ["indeterminate", "In Progress"], ["ready", "Ready to move"], ["late", "Past due"], ["done", "Done"], ["all", "All"]];

function Tasks({ st, act }: { st: State; act: Act }) {
  const param = () => query("s") ?? "open";
  const [chip, setChip] = useState(param);
  const [q, setQ] = useState("");
  const [syncing, setSyncing] = useState(false);
  const [login, setLogin] = useState(false);
  const [proj, setProj] = useState(() => { const v = store("wa-jira-project") ?? "All"; return v === "BHARAG" ? "RAG" : v; });
  const pickProj = (p: string) => { setProj(p); store("wa-jira-project", p); };
  useEffect(() => { const on = () => setChip(param()); addEventListener("wa:nav", on); addEventListener("popstate", on);
    return () => { removeEventListener("wa:nav", on); removeEventListener("popstate", on); }; }, []);
  // "My tasks": assigned to me. "Given to team": tasks I created that someone else works on (kept out of my counts).
  const [view, setView] = useState(() => (query("view") === "team" ? "team" : "mine"));
  const pickView = (v: string) => { setView(v); setMember("All"); history.replaceState(null, "", v === "team" ? "/tasks?view=team" : "/tasks"); };
  const team = view === "team";
  const [member, setMember] = useState(() => query("member") ?? "All");
  const pickMember = (m: string) => { setMember(m); history.replaceState(null, "", m === "All" ? "/tasks?view=team" : `/tasks?view=team&member=${encodeURIComponent(m)}`); };
  const teamAll = st.jira.team ?? [];
  // people I gave tasks to, most open tasks first
  const members = [...new Set(teamAll.map((t) => t.assignee ?? "Unassigned"))]
    .map((m) => ({ m, list: teamAll.filter((t) => (t.assignee ?? "Unassigned") === m) }))
    .sort((a, b) => b.list.filter((t) => t.category !== "done").length - a.list.filter((t) => t.category !== "done").length || a.m.localeCompare(b.m));
  const every = team ? teamAll.filter((t) => member === "All" || (t.assignee ?? "Unassigned") === member) : st.jira.issues, lp = st.jira.last_pull;
  const all = proj === "All" ? every : every.filter((t) => projectOf(t) === proj);
  const tabs = ["All", ...PROJECTS, ...(every.some((t) => projectOf(t) === "Other") ? ["Other"] : [])];
  const late = (t: JiraIssue) => t.category !== "done" && !!t.due && t.due < st.today;
  const test: Record<string, (t: JiraIssue) => boolean> = {
    open: (t) => t.category !== "done", new: (t) => t.category === "new", indeterminate: (t) => t.category === "indeterminate",
    late, done: (t) => t.category === "done", all: () => true, ready: readyToMove,
  };
  const ql = q.trim().toLowerCase();
  const shown = all.filter((t) => (test[chip] ?? test.open)(t) && (!ql || `${t.key} ${t.summary} ${t.status}`.toLowerCase().includes(ql)));
  const sync = async () => { setSyncing(true); await act("/pull", {}, "Synced"); setSyncing(false); };
  return (
    <div className="page">
      <div className="head">
        <div><h1>Jira tasks</h1>
          <p className={`sub${lp && !lp.ok ? " bad" : ""}`}>{!lp ? "Not synced yet" : lp.ok ? `Last sync: ${fmtTime(lp.at)} · ${lp.issues ?? 0} tasks assigned to you` : `Last sync failed: ${lp.reason}`}</p></div>
        <div className="row">
          <button className="btn" onClick={() => setLogin(!login)}><Icon name="edit" size={14} /> {st.jira.login.token_set ? "Change Jira key" : "Add Jira key"}</button>
          <button className="btn" onClick={sync} disabled={syncing}><span className={syncing ? "spin" : ""}><Icon name="loops" size={14} /></span> {syncing ? "Syncing…" : "Sync now"}</button>
        </div>
      </div>
      {login && <JiraLogin st={st} act={act} done={() => setLogin(false)} />}
      {!login && lp && !lp.ok && (
        <div className="banner">{lp.reason?.includes("not set up") ? "Jira is not connected yet." : "Jira did not answer with your login."} Press <b>{st.jira.login.token_set ? "Change Jira key" : "Add Jira key"}</b> and paste your email and API token.</div>
      )}
      <div className="viewswitch" role="tablist" aria-label="Whose tasks">
        <button role="tab" aria-selected={!team} className={!team ? "on" : ""} onClick={() => pickView("mine")}>
          My tasks <b>{st.jira.issues.filter((t) => t.category !== "done").length}</b></button>
        <button role="tab" aria-selected={team} className={team ? "on" : ""} onClick={() => pickView("team")}>
          Given to team <b>{(st.jira.team ?? []).filter((t) => t.category !== "done").length}</b></button>
      </div>
      {team && <p className="tabnote">Tasks you created that someone else works on. They do not count in your own numbers or Work score.</p>}
      {team && (
        <div className="chips members" role="tablist" aria-label="Member">
          {[{ m: "All", list: teamAll }, ...members].map(({ m, list }) => (
            <button key={m} role="tab" aria-selected={member === m} className={`chip${member === m ? " on" : ""}`} onClick={() => pickMember(m)}>
              {m} <b>{list.filter((t) => t.category !== "done").length} / {list.length}</b></button>
          ))}
        </div>
      )}
      <div className="subtabs" role="tablist">{tabs.map((p) => (
        <button key={p} role="tab" aria-selected={proj === p} className={proj === p ? "on" : ""} onClick={() => pickProj(p)}>
          {p} <b title="open / total">{((xs) => `${xs.filter((t) => t.category !== "done").length} / ${xs.length}`)(p === "All" ? every : every.filter((t) => projectOf(t) === p))}</b></button>
      ))}</div>
      <p className="tabnote">Project tabs show <b>open / total</b> tasks.</p>
      <div className={`tots jtots${proj !== "All" ? " one" : ""}`}>
        {tabs.filter((p) => p !== "All" && (proj === "All" || p === proj)).map((p) => {
          const i = PROJECTS.indexOf(p);  // colour stays the same whichever tab is open
          const xs = every.filter((t) => projectOf(t) === p), done = xs.filter((t) => t.category === "done").length;
          const go = (s: string) => { pickProj(p); navigate(`/tasks?s=${s}`); };
          return (
            <div key={p} className={`tot${proj === p ? " picked" : ""}`}>
              <div className="tile-h"><span className={`ic tone-${["green", "teal", "blue", "violet", "closed"][i] ?? "closed"}`}><Icon name="jira" size={14} /></span>{p}</div>
              <div className="tot-row">
                <div><button className="num" onClick={() => go("all")}>{xs.length}</button><small>Total</small></div>
                <div className="o"><button className="num" onClick={() => go("open")}>{xs.length - done}</button><small>Open</small></div>
                <div className="c"><button className="num" onClick={() => go("done")}>{done}</button><small>Done</small></div>
              </div>
            </div>
          );
        })}
        {proj !== "All" && <ProjectScore tasks={all} today={st.today} />}
      </div>
      <div className="chips">
        {TCHIPS.map(([k, label]) => (
          <a key={k} href={`/tasks?s=${k}`} className={`chip t-${k}${chip === k ? " on" : ""}`}>{label} <b>{all.filter(test[k]).length}</b></a>
        ))}
      </div>
      <label className="search"><Icon name="search" size={16} />
        <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search key, title or status" aria-label="Search Jira tasks" /></label>
      {!shown.length && <div className="empty"><b>{all.length ? "Nothing under this filter" : "No Jira tasks yet"}</b></div>}
      {shown.map((t) => (
        <article key={t.key} className={`card task c-${t.category}${late(t) ? " late" : ""}`}>
          <header>
            <div className="ttl">
              <div className="row tight"><span className="pill">{t.status}</span><span className="sid">{t.key}</span>
                {proj === "All" && <span className="tag">{projectOf(t) === "Other" ? t.project_name || t.project : projectOf(t)}</span>}
                {(t.types ?? []).map((x) => <span key={x} className="tag kind">{x}</span>)}
                {team && t.assignee && <span className="tag who">{t.assignee}</span>}
                {!team && t.reporter && t.assignee && t.reporter !== t.assignee && <span className="tag by">created by {t.reporter.split(" ")[0]}</span>}
                {t.priority && <span className="tag">{t.priority}</span>}</div>
              <h2>{t.summary}</h2>
              <div className="stamps">
                {t.due && <span className={late(t) ? "closed-at" : ""}><Icon name="calendar" size={12} /> Due {fmtDue(t.due)}{late(t) ? " · past due" : ""}</span>}
                {t.updated && <span>Updated {fmtTime(t.updated)}</span>}
                {t.resolved && <span className="closed-at"><Icon name="closed" size={12} /> Done {fmtTime(t.resolved)}</span>}
              </div>
              <Steps t={t} />
            </div>
            <div className="row"><JiraAttach k={t.key} />
              <a className="btn" href={t.url} target="_blank" rel="noopener noreferrer"><Icon name="external" size={14} /> Open in Jira</a></div>
          </header>
        </article>
      ))}
    </div>
  );
}

// One project's score (done share and on-time share) and a chart of tasks done in each of the last 8 weeks.
function ProjectScore({ tasks, today }: { tasks: JiraIssue[]; today: string }) {
  const open = tasks.filter((t) => t.category !== "done");
  const late = open.filter((t) => t.due && t.due < today).length;
  const pct = (n: number, of: number) => (of ? Math.round((n / of) * 100) : 100);
  const done = pct(tasks.length - open.length, tasks.length), onTime = pct(open.length - late, open.length);
  const score = Math.round((done + onTime) / 2);
  const tone = score >= 80 ? "good" : score >= 60 ? "ok" : "low";
  const week = 7 * 864e5, end = +new Date(today + "T23:59:59");
  const weeks = Array.from({ length: 8 }, (_, i) => {
    const from = end - (8 - i) * week, to = from + week;
    return { label: new Date(to).toLocaleDateString([], { day: "numeric", month: "short" }),
             n: tasks.filter((t) => t.resolved && +new Date(t.resolved) > from && +new Date(t.resolved) <= to).length };
  });
  const max = Math.max(1, ...weeks.map((w) => w.n));
  const inWork = tasks.filter((t) => t.category === "indeterminate").length, toDo = tasks.filter((t) => t.category === "new").length;
  return (
    <div className="tot pscore">
      <div className="ps-top">
        <Ring pct={score} size={64} cls={tone} label={`${score}`} />
        <div className="ps-parts">
          <div><span>Done</span><b>{done}%</b></div>
          <div><span>On time</span><b>{onTime}%</b></div>
          <div><span>In progress / To do</span><b>{inWork} / {toDo}</b></div>
        </div>
      </div>
      <div className="wk" role="img" aria-label="Tasks done per week, last 8 weeks">
        {weeks.map((w, i) => (
          <div key={i} title={`${w.n} done, week to ${w.label}`}>
            <em>{w.n || ""}</em><i style={{ height: `${4 + (w.n / max) * 44}px` }} className={w.n ? "" : "z"} /><span>{w.label}</span>
          </div>
        ))}
      </div>
      <small className="wk-cap">Tasks done per week, last 8 weeks</small>
    </div>
  );
}

// Pick a file, confirm, and it is uploaded to the Jira task (the one Jira write from this page besides moving tasks).
function JiraAttach({ k }: { k: string }) {
  const input = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [state, setState] = useState("");
  const go = async () => {
    if (!file) return;
    setState("Uploading…");
    try { await upload("/tasks/attach", [file], { key: k }); setState(`Attached ${file.name} to ${k}`); setFile(null); }
    catch (e) { setState(String(e)); }
  };
  return (
    <>
      <input ref={input} type="file" hidden onChange={(e) => { setFile(e.target.files?.[0] ?? null); setState(""); e.target.value = ""; }} />
      {!file && <button className="btn" onClick={() => input.current?.click()}><Icon name="plus" size={14} /> Attach file</button>}
      {file && (
        <span className="confirm-inline">Upload <b>{file.name}</b> to {k} in Jira?
          <button className="btn primary sm" onClick={go}>Upload</button>
          <button className="btn sm" onClick={() => setFile(null)}>Cancel</button></span>
      )}
      {state && <small className="hint-inline">{state}</small>}
    </>
  );
}

// Paste the Jira email and API token. Saved to .env on this laptop; the token is never shown again.
function JiraLogin({ st, act, done }: { st: State; act: Act; done: () => void }) {
  const l = st.jira.login;
  const [v, setV] = useState({ site: l.site, email: l.email, token: "" });
  const [busy, setBusy] = useState(false);
  const save = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    await act("/jira/login", v, "Jira key saved, synced");
    setBusy(false);
    setV((o) => ({ ...o, token: "" }));
    done();
  };
  return (
    <article className="card">
      <header><div className="ttl"><h2>Jira login</h2>
        <small>{l.token_set ? "A key is saved. Paste a new one to replace it." : "No key saved yet."} Create one at id.atlassian.com → Security → API tokens.</small></div></header>
      <form className="edit" onSubmit={save} onKeyDown={(e) => e.key === "Escape" && done()} autoComplete="off">
        <label>Jira site<input value={v.site} onChange={(e) => setV({ ...v, site: e.target.value })} placeholder="https://name.atlassian.net" required /></label>
        <label>Email<input type="email" value={v.email} onChange={(e) => setV({ ...v, email: e.target.value })} placeholder="your Atlassian login" required /></label>
        <label>API token<input type="password" value={v.token} onChange={(e) => setV({ ...v, token: e.target.value })} placeholder="paste the token" autoComplete="new-password" required /></label>
        <div className="row">
          <button className="btn primary" disabled={busy}>{busy ? "Saving…" : "Save and sync"}</button>
          <button type="button" className="btn" onClick={done}>Cancel</button>
          <span className="hint">Saved only in .env on this laptop · never shown again</span>
        </div>
      </form>
    </article>
  );
}

/* ---------------- Projects ---------------- */

const SECTIONS: [keyof ProjectSummaryText, string, string][] = [
  ["done", "What we've done", "closed"], ["working", "What we're working on", "today"],
  ["todo", "What still needs work", "later"], ["blockers", "Blockers", "overdue"],
];
type ProjectSummaryText = { about: string; done: string; working: string; todo: string; blockers: string };

function Project({ name, st, act }: { name: string; st: State; act: Act }) {
  const sum = st.projects[name];
  const repo = st.repos?.[name];
  const [allPrs, setAllPrs] = useState(false);
  const [editing, setEditing] = useState(false);
  const tasks = st.jira.issues.filter((t) => projectOf(t) === name);
  const loopsHere = st.loops.filter((l) => projectOfText(`${l.title} ${l.about}`) === name);
  const byResolved = (a: JiraIssue, b: JiraIssue) => (b.resolved ?? "").localeCompare(a.resolved ?? "");
  const lists: Record<string, { k: string; t: string; href: string; sub: string }[]> = {
    done: [
      ...tasks.filter((t) => t.category === "done").sort(byResolved).slice(0, 8)
        .map((t) => ({ k: t.key, t: t.summary, href: t.url, sub: t.resolved ? `Done ${fmtTime(t.resolved)}` : "Done" })),
    ],
    working: [
      ...tasks.filter((t) => t.category === "indeterminate").map((t) => ({ k: t.key, t: t.summary, href: t.url, sub: t.status })),
      ...loopsHere.filter((l) => !l.closed && (l.state === "today" || l.state === "urgent"))
        .map((l) => ({ k: l.short_id, t: l.title || l.id, href: "/loops?s=all", sub: `Loop · ${l.when}` })),
    ],
    todo: [
      ...tasks.filter((t) => t.category === "new").map((t) => ({ k: t.key, t: t.summary, href: t.url, sub: t.status })),
      ...loopsHere.filter((l) => !l.closed && l.state === "later").map((l) => ({ k: l.short_id, t: l.title || l.id, href: "/loops?s=later", sub: `Loop · ${l.when}` })),
    ],
    blockers: [
      ...tasks.filter((t) => t.category !== "done" && t.due && t.due < st.today).map((t) => ({ k: t.key, t: t.summary, href: t.url, sub: `Past due ${fmtDue(t.due!)}` })),
      ...loopsHere.filter((l) => l.state === "overdue").map((l) => ({ k: l.short_id, t: l.title || l.id, href: "/loops?s=overdue", sub: `Loop · ${l.when}` })),
    ],
  };
  return (
    <div className="page">
      <div className="head">
        <div><span className="eyebrow">Project</span><h1>{name}</h1>
          <p className="sub">{sum.updated_at ? `Summary updated ${fmtTime(sum.updated_at)} by ${sum.updated_by === "owner" ? "you" : "Claude"}` : "No summary yet: ask Claude to write it, or press Edit summary."}</p></div>
        <button className="btn" onClick={() => setEditing(!editing)}><Icon name="edit" size={14} /> Edit summary</button>
      </div>

      {editing ? (
        <article className="card"><header><div className="ttl"><h2>Edit summary</h2></div></header>
          <EditBox fields={{ about: sum.about, done: sum.done, working: sum.working, todo: sum.todo, blockers: sum.blockers }}
            onCancel={() => setEditing(false)}
            onSave={(v) => act("/projects/edit", { project: name, ...v }, "Saved").then(() => setEditing(false))} />
        </article>
      ) : (
        <>
          <div className="split proj-top">
            <section className="panel"><h3>About the project</h3><p className="prose">{sum.about || "Not written yet."}</p></section>
            <ProjectScore tasks={tasks} today={st.today} />
          </div>
          <div className="proj-grid">
            {SECTIONS.map(([k, label, tone]) => (
              <section key={k} className={`panel psec s-${tone}`}>
                <div className="panel-h"><h3>{label}</h3><small>{lists[k].length} live</small></div>
                {sum[k] && <p className="prose">{sum[k]}</p>}
                <ul className="plist">
                  {lists[k].slice(0, 10).map((x) => (
                    <li key={x.k + x.t}><a href={x.href} target={x.href.startsWith("http") ? "_blank" : undefined} rel="noopener noreferrer">
                      <code>{x.k}</code><span>{x.t}</span></a><small>{x.sub}</small></li>
                  ))}
                  {!lists[k].length && <li className="none">Nothing from Jira or loops.</li>}
                </ul>
              </section>
            ))}
          </div>
          {repo && (
            <section className="panel repo">
              <div className="panel-h"><h3>Repo · <a href={`https://github.com/${repo.repo}`} target="_blank" rel="noopener noreferrer">{repo.repo}</a></h3>
                <small className={repo.ok ? "" : "bad"}>{repo.ok ? `Checked ${fmtTime(repo.at)}` : `Last check failed: ${repo.reason}`}</small></div>
              <div className="proj-grid">
                {([["My open pull requests", repo.open.filter((p) => allPrs || p.mine), "created"], ["Recently merged", repo.merged, "merged"]] as const).map(([label, list, when]) => (
                  <div key={label}><h4>{allPrs && label.startsWith("My") ? "All open pull requests" : label} <small>{list.length}</small>
                    {label.startsWith("My") && <button className="linkbtn" onClick={() => setAllPrs(!allPrs)}>{allPrs ? "Show only mine" : `Show all ${repo.open.length}`}</button>}</h4>
                    <ul className="plist">
                      {list.slice(0, 8).map((p) => (
                        <li key={p.number}><a href={p.url} target="_blank" rel="noopener noreferrer"><code>#{p.number}</code><span>{p.title}</span></a>
                          <small>{p.branch}{(p as any).committers?.length ? ` · ${(p as any).committers.join(", ")}` : p.author ? ` · ${p.author}` : ""}{p[when] ? ` · ${fmtTime(p[when])}` : ""}{p.draft ? " · draft" : ""}</small></li>
                      ))}
                      {!list.length && <li className="none">None.</li>}
                    </ul></div>
                ))}
              </div>
            </section>
          )}
        </>
      )}
    </div>
  );
}

/* ---------------- Drafts ---------------- */

export type Act = (path: string, form: Record<string, string>, msg?: string) => Promise<void>;
type Confirm = (msg: string, ok: string, run: () => void) => void;

function Drafts({ k, st, act, copy, confirm }: { k: DraftKey; st: State; act: Act; copy: (t: string) => void; confirm: Confirm }) {
  const d = st.drafts[k];
  const [editing, setEditing] = useState<number | null>(null);
  useEffect(() => setEditing(null), [k]);
  return (
    <div className="page">
      <div className="subtabs" role="tablist">{DRAFT_KEYS.map((x) => (
        <a key={x} role="tab" aria-selected={x === k} href={`/${x}`} className={x === k ? "on" : ""}>
          {SHORT[x]} <b>{st.drafts[x].sections.length}</b></a>
      ))}</div>
      <div className="head">
        <div><h1>{d.title}</h1><p className="sub">Ready to paste · <code>{d.path}</code></p></div>
        <div className="row">
          <button className="btn" disabled={!d.undo} onClick={() => act("/undo", { f: k })}><Icon name="undo" size={14} /> Undo{d.undo ? ` (${d.undo})` : ""}</button>
          <button className="btn" disabled={!d.redo} onClick={() => act("/redo", { f: k })}><Icon name="redo" size={14} /> Redo{d.redo ? ` (${d.redo})` : ""}</button>
          <button className="btn danger" disabled={!d.sections.length}
            onClick={() => confirm(`Clear ALL sections from ${d.path}? Undo can bring them back.`, "Clear all", () => act("/clearall", { f: k }, "Cleared"))}>Clear all</button>
          <button className="btn" disabled={!d.undo && !d.redo}
            onClick={() => confirm("Forget undo history? Cleared sections cannot come back after this.", "Forget", () => act("/forget", { f: k }))}>Forget history</button>
        </div>
      </div>
      {!d.sections.length && <div className="empty"><b>Nothing here yet</b><span>Drafts written to <code>{d.path}</code> show up here.</span></div>}
      {d.sections.map((s) => (
        <article key={s.i + s.title} className={`card${s.state ? " " + s.state : ""}`}>
          <header>
            <div className="ttl">
              {s.due && <span className="due">{s.due}</span>}
              <h2>{s.title}</h2>
              <small>{s.generated ? `Generated ${fmtTime(s.generated)} · ` : ""}{s.body.split("\n").length} lines · {s.body.length} chars</small>
            </div>
            <div className="row">
              <button className="btn primary" onClick={() => copy(s.body)}><Icon name="copy" size={14} /> Copy</button>
              <button className="btn" onClick={() => setEditing(editing === s.i ? null : s.i)}><Icon name="edit" size={14} /> Edit</button>
              <button className="btn danger" onClick={() => confirm("Clear this section?", "Clear", () => act("/clear", { f: k, i: String(s.i) }, "Cleared"))}>Clear</button>
            </div>
          </header>
          {editing === s.i
            ? <EditBox fields={{ body: s.body }} onCancel={() => setEditing(null)}
              onSave={(v) => act("/edit", { f: k, i: String(s.i), body: v.body }, "Saved").then(() => setEditing(null))} />
            : <pre>{s.body}</pre>}
        </article>
      ))}
    </div>
  );
}

/* ---------------- Loops ---------------- */

function Loops({ st, counts, act, copy, confirm }: { st: State; counts: Record<LoopState, number>; act: Act; copy: (t: string) => void; confirm: Confirm }) {
  const hashParam = query;
  const [chip, setChip] = useState(hashParam("s") ?? "all");
  const [kind, setKind] = useState(hashParam("k") ?? "");  // "loop" / "watch" from the totals cards
  const [q, setQ] = useState("");
  const [adding, setAdding] = useState(false);
  const [pulling, setPulling] = useState(false);
  const [sort, setSort] = useState(() => store("wa-sort") ?? "due");
  const pickSort = (v: string) => { setSort(v); store("wa-sort", v); };
  const pull = async () => {
    setPulling(true);
    await act("/pull", {}, "Pulled loops and watches");
    setPulling(false);
  };
  useEffect(() => {
    const on = () => { setChip(hashParam("s") ?? "all"); setKind(hashParam("k") ?? ""); };
    addEventListener("wa:nav", on);
    addEventListener("popstate", on);
    return () => { removeEventListener("wa:nav", on); removeEventListener("popstate", on); };
  }, []);
  const ql = q.trim().toLowerCase();
  const shown = sortLoops(st.loops.filter((l) => (chip === "all" ? !l.closed : chip === "total" ? true : chip === "ready" ? isReady(l) : l.state === chip) &&
    (!kind || l.kind === kind) &&
    (!ql || [l.id, l.title, l.about, l.how_to_close, l.close_msg, l.kind].join(" ").toLowerCase().includes(ql))), sort);
  const all = st.loops.length - counts.closed;
  const ready = st.loops.filter(isReady).length;
  const newIds = new Set((st.last_pull?.new ?? []).map((n) => n.id));

  return (
    <div className="page">
      <div className="head">
        <div><h1>Loops &amp; watches</h1><p className={`sub${st.last_pull && !st.last_pull.ok ? " bad" : ""}`}>Last pull: {pullText(st)}</p></div>
        <div className="row">
          <button className="btn" onClick={pull} disabled={pulling} title="Read your loops and watches from the dashboard tab in Chrome (read only)">
            <span className={pulling ? "spin" : ""}><Icon name="loops" size={14} /></span> {pulling ? "Pulling…" : "Pull loops & watches"}</button>
          <button className="btn primary" onClick={() => setAdding(!adding)}><Icon name="plus" size={14} /> Add loop</button>
        </div>
      </div>
      {adding && (
        <article className="card">
          <header><div className="ttl"><h2>New loop</h2></div></header>
          <EditBox fields={{ title: "", due: "", urgent: "", about: "", how_to_close: "", close_msg: "" }} onCancel={() => setAdding(false)}
            onSave={(v) => v.title ? act("/loops/add", v, "Added").then(() => setAdding(false)) : Promise.resolve()} />
        </article>
      )}
      <PullResult st={st} />
      <Totals loops={st.loops} />
      <div className="chips">
        {(["all", "ready", ...STATES] as const).map((s) => (
          <a key={s} href={`/loops?s=${s}`} className={`chip c-${s}${chip === s ? " on" : ""}`}>
            {s === "all" ? "All" : s === "ready" ? "Ready to close" : LABEL[s]} <b>{s === "all" ? all : s === "ready" ? ready : counts[s]}</b></a>
        ))}
      </div>
      {(kind || chip === "total") && (
        <div className="kindbar">Showing <b>{chip === "total" ? "all, open and closed" : chip === "closed" ? "Done" : chip === "all" ? "open" : chip}</b>
          {kind && <> · <b>{kind === "loop" ? "loops" : "watches"}</b> only</>} · {shown.length}
          <a href="/loops?s=all" className="linkbtn">Clear</a></div>
      )}
      <div className="findbar">
        <label className="search"><Icon name="search" size={16} />
          <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search id, short id or text" aria-label="Search loops" /></label>
        <label className="sort">Sort by
          <select value={sort} onChange={(e) => pickSort(e.target.value)}>
            {Object.entries(SORTS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select></label>
      </div>
      {!shown.length && <div className="empty"><b>Nothing under this filter</b></div>}
      {shown.map((l) => <LoopCard key={l.id} l={l} fresh={newIds.has(l.id)} act={act} copy={copy} confirm={confirm} />)}
    </div>
  );
}

const SORTS: Record<string, string> = {
  due: "Due date (overdue first)", opened_new: "Newest opened", opened_old: "Oldest opened",
  closed_new: "Recently closed", title: "Title A–Z", kind: "Loops, then watches",
};
const ms = (d: Date | string | null | undefined) => (d ? +new Date(d) || 0 : 0);
function sortLoops(list: Loop[], how: string): Loop[] {
  const by: Record<string, (a: Loop, b: Loop) => number> = {
    due: () => 0,  // the server already sends them overdue -> today -> urgent -> later, then by due date
    opened_new: (a, b) => ms(openedAt(b)) - ms(openedAt(a)),
    opened_old: (a, b) => ms(openedAt(a)) - ms(openedAt(b)),
    closed_new: (a, b) => ms(b.closed_on || b.closed_at) - ms(a.closed_on || a.closed_at),
    title: (a, b) => (a.title || a.id).localeCompare(b.title || b.id),
    kind: (a, b) => a.kind.localeCompare(b.kind),
  };
  return [...list].sort(by[how] ?? by.due);  // stable: ties keep the server's order
}

// What the latest pull brought in, on one slim line; the list of new items opens on demand.
function PullResult({ st }: { st: State }) {
  const p = st.last_pull;
  const [open, setOpen] = useState(false);
  if (!p?.ok || (!p.new && !p.closed)) return null;
  const neu = p.new ?? [], done = p.closed ?? [];
  const byId = new Map(st.loops.map((l) => [l.id, l]));
  const any = neu.length + done.length > 0;
  const nl = neu.filter((n) => n.kind === "loop").length;
  const dl = done.filter((i) => byId.get(i)?.kind === "loop").length;
  return (
    <section className="pullres">
      <div className="pr-h"><Icon name="loops" size={14} />
        <b>Latest pull · {fmtTime(p.at)}</b>
        <span className="ps new">New: <b>{nl}</b> loops, <b>{neu.length - nl}</b> watches</span>
        <span className="ps done">Closed: <b>{dl}</b> loops, <b>{done.length - dl}</b> watches</span>
        {any && <button className="linkbtn" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? "Hide" : "Show"}</button>}
      </div>
      {open && neu.length > 0 && <ul className="pr-list">{neu.map((n) => (
        <li key={n.id}><span className="tag">{n.kind}</span><code>{n.id.slice(-4)}</code><span>{n.title || n.id}</span>
          <em>{byId.get(n.id)?.closed ? "Done" : "Open"}</em></li>
      ))}</ul>}
      {open && done.length > 0 && <p className="pr-done">Moved to Done: {done.map((i) => i.slice(-4)).join(", ")}</p>}
    </section>
  );
}

// Totals for the All tab: loops and watches, each split open / closed.
function Totals({ loops }: { loops: Loop[] }) {
  const card = (kind: string, label: string, icon: string, tone: string) => {
    const xs = loops.filter((l) => l.kind === kind), closed = xs.filter((l) => l.closed).length;
    return (
      <div className="tot">
        <div className="tile-h"><span className={`ic tone-${tone}`}><Icon name={icon} size={14} /></span>{label}</div>
        <div className="tot-row">
          <div><a href={`/loops?s=total&k=${kind}`}>{xs.length}</a><small>Total</small></div>
          <div className="o"><a href={`/loops?s=all&k=${kind}`}>{xs.length - closed}</a><small>Open</small></div>
          <div className="c"><a href={`/loops?s=closed&k=${kind}`}>{closed}</a><small>Closed</small></div>
        </div>
      </div>
    );
  };
  return <div className="tots">{card("loop", "Loops", "loops", "teal")}{card("watch", "Watches", "today", "violet")}</div>;
}

function LoopCard({ l, fresh, act, copy, confirm }: { l: Loop; fresh: boolean; act: Act; copy: (t: string) => void; confirm: Confirm }) {
  const [editing, setEditing] = useState(false);
  const [more, setMore] = useState(false);
  const hasMore = !!(l.how_to_close || l.close_msg);
  const web = (u?: string | null) => (u && /^https:\/\//.test(u) ? u : "");
  // The loop lives on the dashboard now; its Airtable record (l.link) can be gone or need another login.
  const link = /^LOOP-\d+-[A-Z0-9]{4}$/.test(l.id) ? `https://dashboard.bhanetwork.org/open-loops/${l.id}` : "";
  const slack = web(l.slack);
  const opened = openedAt(l);
  const closedRaw = l.closed ? l.closed_on || l.closed_at : null;  // the dashboard's time first, else when it went to Done here
  const closedAt = closedRaw && !isNaN(+new Date(closedRaw)) ? new Date(closedRaw) : null;
  return (
    <article className={`card loop s-${l.state}`}>
      <header>
        <div className="ttl">
          <div className="row tight"><span className="pill">{LABEL[l.state]}</span><span className="tag">{l.kind || "loop"}</span>
            {isReady(l) && <span className="tag ready">Ready to close</span>}
            {fresh && <span className="tag new">New</span>}
            <span className="sid">{l.short_id}</span></div>
          <h2>{l.title || l.id}</h2>
          <small>{l.due ? `${fmtDue(l.due)} · ${l.when}` : "No due date"}{l.status ? ` · ${l.status}` : ""}</small>
          <div className="stamps">
            {opened && <span><Icon name="calendar" size={12} /> Opened {fmtStamp(opened)}</span>}
            {closedAt && <span className="closed-at"><Icon name="closed" size={12} /> Closed {fmtStamp(closedAt)}</span>}
          </div>
        </div>
        <div className="row">
          <button className="btn" onClick={() => setEditing(!editing)}><Icon name="edit" size={14} /> Edit</button>
          {!l.closed && <button className="btn danger"
            onClick={() => confirm("Mark this done? It moves to the Done tab and stays in the file.", "Yes, done", () => act("/loops/done", { id: l.id }, "Marked done"))}>Done</button>}
          {l.closed && <button className="btn"
            onClick={() => confirm("Mark this as undone? It goes back to the open loops, and a pull will not close it again.", "Mark as undone", () => act("/loops/undone", { id: l.id }, "Marked as undone"))}>
            <Icon name="undo" size={14} /> Mark as undone</button>}
          {slack && <a className="btn" href={slack} target="_blank" rel="noopener noreferrer" onClick={openDebug}><Icon name="slack" size={14} /> Open Slack</a>}
          {link && <a className="btn" href={link} target="_blank" rel="noopener noreferrer" onClick={openDebug}><Icon name="external" size={14} /> Open loop</a>}
          <ProofButton id={l.id} act={act} />
        </div>
      </header>
      {editing ? (
        <EditBox fields={{ about: l.about, how_to_close: l.how_to_close, close_msg: l.close_msg, due: l.due ?? "", urgent: l.urgent ? "1" : "" }}
          onCancel={() => setEditing(false)}
          onSave={(v) => act("/loops/edit", { id: l.id, ...v }, "Saved").then(() => setEditing(false))} />
      ) : (
        <>
          {l.about && <Block label="About loop" text={l.about} />}
          {(l.proof ?? []).length > 0 && (
            <div className="blk proofs"><div className="lbl">Proof files</div>
              <div className="msg-files">{l.proof!.map((f) => (
                <a key={f.file} href={`/files/${f.file}`} target="_blank" rel="noopener noreferrer" className="filechip">
                  {f.type.startsWith("image/") ? <img src={`/files/${f.file}`} alt={f.name} /> : <Icon name="bha" size={14} />}
                  <span>{f.name}</span>{f.drive ? <small>· on Drive</small> : f.drive_error ? <small className="bad" title={f.drive_error}>· not on Drive</small> : <small>· copying to Drive…</small>}</a>
              ))}</div>
              {l.proof!.some((f) => f.drive_error) && (
                <div className="row tight"><small className="bad">{l.proof!.find((f) => f.drive_error)!.drive_error}</small>
                  <button className="btn sm" onClick={() => act("/loops/proof/drive", { id: l.id }, "Trying Drive again")}>Retry Drive</button>
                  <a className="btn sm" href="https://drive.google.com/drive/folders/12-QJZ3GSF2gxiUagLwlYpCDdOmOpAkYN" target="_blank" rel="noopener noreferrer" onClick={openDebug}>Open Drive folder</a></div>
              )}</div>
          )}
          {hasMore && (
            <button className="more" aria-expanded={more} onClick={() => setMore(!more)}>
              {more ? "Hide" : "Show"} how to close{l.close_msg ? " & reply" : ""}
              <i className={`caret${more ? " up" : ""}`}><Icon name="chevron" size={14} /></i>
            </button>
          )}
          {more && l.how_to_close && <Block cls="how" label="How to close" text={l.how_to_close} />}
          {more && l.close_msg && <Block cls="cls" label="Close msg" text={l.close_msg}
            extra={<button className="btn primary sm" onClick={() => copy(l.close_msg)}><Icon name="copy" size={13} /> Copy close msg</button>} />}
        </>
      )}
    </article>
  );
}

// Open in the debug-port Chrome (signed in to BHA Slack). If it is not running, the normal link opens instead.
function openDebug(e: React.MouseEvent<HTMLAnchorElement>) {
  const a = e.currentTarget;
  e.preventDefault();
  post("/open", { url: a.href }).catch(() => window.open(a.href, "_blank", "noopener,noreferrer"));
}

function ProofButton({ id, act }: { id: string; act: Act }) {
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const pick = async (files: File[]) => {
    if (!files.length) return;
    setBusy(true);
    try { await upload("/loops/proof", files, { id }); await act("", {}, `Added ${files.length} proof file${files.length > 1 ? "s" : ""}`); }
    catch (e) { await act("", {}, String(e)); }
    setBusy(false);
  };
  return (
    <>
      <input ref={input} type="file" multiple hidden onChange={(e) => { pick(Array.from(e.target.files ?? [])); e.target.value = ""; }} />
      <button className="btn" disabled={busy} onClick={() => input.current?.click()}><Icon name="plus" size={14} /> {busy ? "Adding…" : "Add proof"}</button>
    </>
  );
}

function Block({ cls = "", label, text, extra }: { cls?: string; label: string; text: string; extra?: ReactNode }) {
  return <div className={`blk ${cls}`}><div className="lbl">{label}{extra}</div><pre>{text}</pre></div>;
}

const FIELD_LABEL: Record<string, string> = {
  title: "Title", body: "Text", about: "About", done: "What we've done", working: "What we're working on", todo: "What still needs work", blockers: "Blockers", how_to_close: "How to close", close_msg: "Close msg", due: "Due", urgent: "Urgent",
};

// One edit form for drafts and loops. Ctrl+Enter saves, Esc cancels. Empty "urgent" means unticked.
function EditBox({ fields, onSave, onCancel }: { fields: Record<string, string>; onSave: (v: Record<string, string>) => Promise<void>; onCancel: () => void }) {
  const [v, setV] = useState(fields);
  const [busy, setBusy] = useState(false);
  const save = async (e?: FormEvent) => {
    e?.preventDefault();
    if (busy) return;
    setBusy(true);
    const out = { ...v };
    if (!out.urgent) delete out.urgent;  // the server treats any "urgent" key as ticked
    try { await onSave(out); } finally { setBusy(false); }
  };
  const keys = (e: KeyboardEvent) => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); save(); }
    if (e.key === "Escape") onCancel();
  };
  const set = (k: string, x: string) => setV((o) => ({ ...o, [k]: x }));
  const rows = (s: string) => Math.min(s.split("\n").length + 2, 24);
  return (
    <form className="edit" onSubmit={save} onKeyDown={keys}>
      {"title" in v && <label>Title<input autoFocus required value={v.title} onChange={(e) => set("title", e.target.value)} placeholder="e.g. L4WA – Stage 1 record" /></label>}
      {["body", "about", "done", "working", "todo", "blockers", "how_to_close", "close_msg"].filter((k) => k in v).map((k, i) => (
        <label key={k}>{FIELD_LABEL[k]}
          <textarea autoFocus={i === 0 && !("title" in v)} rows={rows(v[k])} value={v[k]} onChange={(e) => set(k, e.target.value)} /></label>
      ))}
      {"due" in v && (
        <div className="row">
          <label className="inline">Due <input type="date" value={v.due} onChange={(e) => set("due", e.target.value)} /></label>
          <label className="inline chk"><input type="checkbox" checked={!!v.urgent} onChange={(e) => set("urgent", e.target.checked ? "1" : "")} /> Urgent</label>
        </div>
      )}
      <div className="row">
        <button className="btn primary" disabled={busy}>{busy ? "Saving…" : "Save"}</button>
        <button type="button" className="btn" onClick={onCancel}>Cancel</button>
        <span className="hint">Ctrl+Enter to save · Esc to cancel</span>
      </div>
    </form>
  );
}

// The WA logo that floats over the whole desktop, outside the browser (scripts/desk.py as a user service)
function DeskToggle({ toast }: { toast: (t: string) => void }) {
  const [on, setOn] = useState<boolean | null>(null);
  useEffect(() => { fetch("/api/desk").then((r) => r.json()).then((d) => setOn(d.on)).catch(() => {}); }, []);
  if (on === null) return null;
  const flip = async () => {
    const r = await fetch("/desk/toggle", { method: "POST", headers: { "X-WA": "1", "Content-Type": "application/x-www-form-urlencoded" },
      body: `on=${on ? "0" : "1"}` });
    if (!r.ok) return toast("Could not change the desktop WA logo");
    const d = await r.json(); setOn(d.on);
    toast(d.on ? "WA logo on over the whole desktop" : "WA logo off for the whole desktop");
  };
  return <button className={`iconbtn desk-tog${on ? " on" : ""}`} onClick={flip} aria-pressed={on}
    title={on ? "WA logo over the whole desktop: on (click to turn off)" : "WA logo over the whole desktop: off (click to turn on)"}
    aria-label="WA logo over the whole desktop"><img src="/favicon.svg" alt="" /></button>;
}
