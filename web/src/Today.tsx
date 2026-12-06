import type { JiraIssue, Loop, State } from "./api";
import { ROUTINE } from "./Bell";
import { Icon } from "./icons";

type Row = { k: string; t: string; href?: string; sub?: string; ext?: boolean; tone?: string };
const localDay = (iso?: string | null) => (iso ? new Date(iso).toLocaleDateString("en-CA") : "");
const hmNow = () => new Date().toTimeString().slice(0, 5);

function List({ title, icon, tone, rows, empty }: { title: string; icon: string; tone: string; rows: Row[]; empty: string }) {
  return (
    <div className="tsub">
      <h4><span className={`ic tone-${tone}`}><Icon name={icon} size={13} /></span>{title}<small>{rows.length}</small></h4>
      <ul className="plist">
        {rows.slice(0, 12).map((r, i) => (
          <li key={r.k + i} className={r.tone ? `t-${r.tone}` : ""}>
            {r.href ? <a href={r.href} target={r.ext ? "_blank" : undefined} rel="noopener noreferrer"><code>{r.k}</code><span>{r.t}</span></a>
              : <span className="plain"><code>{r.k}</code><span>{r.t}</span></span>}
            {r.sub && <small>{r.sub}</small>}
          </li>
        ))}
        {!rows.length && <li className="none">{empty}</li>}
        {rows.length > 12 && <li className="none">and {rows.length - 12} more</li>}
      </ul>
    </div>
  );
}

const loopRow = (l: Loop, extra = ""): Row => ({ k: l.short_id, t: l.title || l.id, href: `/loops?s=${l.state === "closed" ? "closed" : l.state}`,
  sub: [l.when, extra].filter(Boolean).join(" · ") });
const jiraRow = (t: JiraIssue, sub: string): Row => ({ k: t.key, t: t.summary, href: t.url, ext: true, sub });

export default function Today({ st }: { st: State }) {
  const day = st.today, now = hmNow();
  const weekday = new Date().getDay() >= 1 && new Date().getDay() <= 5;
  const open = st.loops.filter((l) => !l.closed);

  // ---- what I need to do
  const urgentLoops = open.filter((l) => l.state === "overdue" || l.state === "today")
    .map((l) => ({ ...loopRow(l, l.how_to_close ? `how: ${l.how_to_close.split("\n")[0].slice(0, 70)}` : ""), tone: l.state === "overdue" ? "late" : "" }));
  const ready = open.filter((l) => l.close_msg?.trim()).map((l) => loopRow(l, "close msg written: attach proof, post, press Done"));
  const jiraTodo = st.jira.issues.filter((t) => t.category !== "done" && ((t.due && t.due <= day) || t.category === "new"))
    .map((t) => ({ ...jiraRow(t, t.due && t.due < day ? `past due ${t.due}` : t.due === day ? "due today" : t.status), tone: t.due && t.due < day ? "late" : "" }));
  const routineLeft = (weekday ? ROUTINE : []).filter(([t]) => t >= now).map(([t, who, what]) => ({ k: t, t: `${who}: ${what}` }));
  const remToday = st.reminders.filter((r) => !r.done && r.at.slice(0, 10) <= day)
    .map((r) => ({ k: r.at.slice(11), t: r.text, sub: r.at.slice(0, 10) < day ? "from an earlier day" : "", tone: r.at.slice(0, 10) < day ? "late" : "" }));

  // ---- what is going on
  const working = st.jira.issues.filter((t) => t.category === "indeterminate").map((t) => jiraRow(t, t.status));
  const inProgressLoops = open.filter((l) => /progress/i.test(l.status) && l.state !== "overdue" && l.state !== "today").map((l) => loopRow(l, l.status));
  const prs: Row[] = Object.entries(st.repos ?? {}).flatMap(([proj, r]) =>
    r.open.map((p) => ({ k: `#${p.number}`, t: p.title, href: p.url, ext: true, sub: `${proj} · ${p.branch}` })));
  const pend = (st.pending_actions ?? []).map((a) => ({ k: "Apply?", t: a.type.replace(/_/g, " "), href: `/bot?c=${a.sid}`, sub: "WA Bot change waiting for you" }));

  // ---- what I have done today
  const doneLoops = st.loops.filter((l) => l.closed && (localDay(l.closed_on) === day || localDay(l.closed_at) === day)).map((l) => loopRow(l, "closed"));
  const doneJira = st.jira.issues.filter((t) => localDay(t.resolved) === day).map((t) => jiraRow(t, "Done"));
  const merged: Row[] = Object.entries(st.repos ?? {}).flatMap(([proj, r]) =>
    r.merged.filter((p) => localDay(p.merged) === day).map((p) => ({ k: `#${p.number}`, t: p.title, href: p.url, ext: true, sub: `${proj} · merged` })));
  const drafts: Row[] = (["bha", "jira", "stacx"] as const).flatMap((k) =>
    st.drafts[k].sections.filter((s) => s.generated && localDay(new Date(s.generated * 1000).toISOString()) === day)
      .map((s) => ({ k: k.toUpperCase(), t: s.title, href: `/${k}`, sub: "draft written" })));
  const edits = st.today_changes.filter((c) => c.kind === "item" && c.op === "update").length;

  const todoN = urgentLoops.length + jiraTodo.filter((r) => r.tone === "late").length + remToday.length;
  const ask = encodeURIComponent("Look at today: what should I do first, what is going on, and what have I done? Short plan please.");

  return (
    <div className="page">
      <div className="head">
        <div><span className="eyebrow">About today</span>
          <h1>{new Date().toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" })}</h1>
          <p className="sub">{todoN} thing{todoN === 1 ? "" : "s"} need you now · {working.length} task{working.length === 1 ? "" : "s"} in progress ·
            {" "}{doneLoops.length + doneJira.length + merged.length + drafts.length} done today{edits ? ` · ${edits} loop edits` : ""}</p></div>
        <a className="btn primary" href={`/bot?ask=${ask}`}><Icon name="slack" size={14} /> Ask WA Bot for a plan</a>
      </div>
      <div className="today-grid">
        <section className="panel psec s-overdue"><h3>What I need to do</h3>
          <List title="Loops overdue or due today" icon="overdue" tone="red" rows={urgentLoops} empty="Nothing overdue or due today." />
          <List title="Ready to close" icon="closed" tone="teal" rows={ready} empty="No loop has a close msg waiting." />
          <List title="Jira: past due or to do" icon="jira" tone="blue" rows={jiraTodo} empty="Nothing in Jira needs starting." />
          <List title="Routine still left today" icon="today" tone="today" rows={routineLeft} empty={weekday ? "Routine done for today." : "Weekend: no routine."} />
          <List title="Reminders" icon="bell" tone="urgent" rows={remToday} empty="No reminders due today." />
        </section>
        <section className="panel psec s-today"><h3>What's going on</h3>
          <List title="Jira in progress" icon="jira" tone="urgent" rows={working} empty="No Jira task in progress." />
          <List title="Loops in progress" icon="loops" tone="teal" rows={inProgressLoops} empty="No other loop marked in progress." />
          <List title="Open pull requests" icon="external" tone="violet" rows={prs} empty="No open pull requests." />
          <List title="Waiting for your Apply" icon="edit" tone="blue" rows={pend} empty="No WA Bot change waiting." />
        </section>
        <section className="panel psec s-later"><h3>What I've done today</h3>
          <List title="Loops and watches closed" icon="closed" tone="green" rows={doneLoops} empty="None closed yet today." />
          <List title="Jira tasks done" icon="jira" tone="green" rows={doneJira} empty="No Jira task finished yet today." />
          <List title="Pull requests merged" icon="external" tone="violet" rows={merged} empty="No PR merged today." />
          <List title="Drafts written" icon="bha" tone="brown" rows={drafts} empty="No draft written yet today." />
        </section>
      </div>
    </div>
  );
}
