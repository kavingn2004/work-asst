// Shapes returned by GET /api/state (app/server.py api_state). State rules are computed in Python.
export type LoopState = "overdue" | "today" | "urgent" | "later" | "closed";

export interface Section {
  i: number;
  title: string;
  body: string;
  generated: number | null;  // epoch seconds
  due: string;
  state: string;
}

export interface DraftTab {
  title: string;
  path: string;
  sections: Section[];
  undo: number;
  redo: number;
}

export interface Loop {
  id: string;
  short_id: string;
  kind: string;
  source: string;
  title: string;
  status: string;
  link: string | null;   // the loop record (Airtable)
  slack?: string | null; // its Slack thread
  due: string | null;
  urgent: boolean;
  about: string;
  how_to_close: string;
  close_msg: string;
  closed: boolean;
  proof?: UploadedFile[];  // proof files kept with the loop
  closed_at?: string | null;  // when it went to Done here (Done button or the pull that saw it closed)
  closed_on?: string | null;  // the dashboard's own close time
  raised?: string | null;
  state: LoopState;
  when: string;
}

export interface LastPull {
  at: string;
  ok: boolean;
  reason?: string;
  loops?: number;
  watches?: number;
  new?: { id: string; kind: string; title: string }[];  // ids this pull added
  closed?: string[];                                    // ids this pull moved to Done
}

export interface JiraIssue {
  key: string;
  summary: string;
  status: string;
  category: "new" | "indeterminate" | "done";  // Jira's buckets: To Do, In Progress (any working state), Done
  priority: string | null;
  type: string | null;
  project: string | null;
  project_name?: string | null;
  labels?: string[];
  parent?: string | null;  // parent epic title
  types?: string[];        // task-type labels (implementation, plan, …, physical)
  assignee?: string | null;
  reporter?: string | null;  // who created the task
  steps?: { repo: string | null; done: string | null; git: string | null };  // when each required comment appeared
  in_order?: boolean;
  due: string | null;
  created: string | null;
  updated: string | null;
  resolved: string | null;
  url: string;
}

export interface RepoPR {
  number: number; title: string; url: string; branch: string; author: string | null;
  created: string | null; merged: string | null; draft: boolean;
  committers?: string[]; mine?: boolean;  // mine: has a commit by Kavin's own identity (not the shared account)
}

export interface Reminder { id: string; text: string; at: string; repeat: "none" | "weekdays"; done: boolean }

export interface Note { id: string; title?: string; text: string; updated: string }

export interface ProjectSummary {
  about: string; done: string; working: string; todo: string; blockers: string;
  updated_at: string | null; updated_by: string | null;
}

export interface State {
  today: string;
  drafts: Record<"bha" | "jira" | "stacx", DraftTab>;
  loops: Loop[];
  last_pull: LastPull | null;
  jira: { issues: JiraIssue[]; team: JiraIssue[]; last_pull: { at: string; ok: boolean; reason?: string; issues?: number } | null;
          login: { site: string; email: string; token_set: boolean } };
  projects: Record<string, ProjectSummary>;
  project_words?: Record<string, string>;  // project -> regex for grouping Jira tasks, in match order
  reminders: Reminder[];
  notes: Note[];
  pending_actions: { id: string; sid: string; type: string }[];
  today_changes: { at: string; kind: string; id: string; op: string }[];
  routine_done: Record<string, string>;  // routine item -> time ticked today
  routine_tasks: string[];               // Jira keys picked as today's tasks
  jira_cleanup_today: string[];          // finished today but long idle before: a clean-up, not today's work
  repos: Record<string, { repo: string; ok: boolean; reason: string; at: string;
    open: RepoPR[]; merged: RepoPR[] }>;
}

export type DraftKey = keyof State["drafts"];
export const DRAFT_KEYS: DraftKey[] = ["bha", "jira", "stacx"];

export async function getState(): Promise<State> {
  const r = await fetch("/api/state");
  if (!r.ok) throw new Error(`state ${r.status}`);
  return r.json();
}

// The Python server's existing form routes; X-WA makes them answer 204 instead of a redirect.
export interface UploadedFile { name: string; file: string; size: number; type: string; at: string; drive?: string | null; drive_error?: string | null }

// multipart upload to one of the page's upload routes; returns the server's JSON.
export async function upload(path: string, files: File[], fields: Record<string, string> = {}): Promise<any> {
  const fd = new FormData();
  Object.entries(fields).forEach(([k, v]) => fd.append(k, v));
  files.forEach((f) => fd.append("file", f, f.name));
  const r = await fetch(path, { method: "POST", headers: { "X-WA": "1" }, body: fd });
  if (!r.ok) throw new Error(errText(await r.text(), r.status));
  return r.json();
}

export async function post(path: string, form: Record<string, string>): Promise<void> {
  const r = await fetch(path, {
    method: "POST",
    headers: { "X-WA": "1", "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams(form),
  });
  if (!r.ok) throw new Error(errText(await r.text(), r.status));
}

// A readable one-line reason from an error response (plain text, or an HTML page as a fallback).
export function errText(body: string, status: number): string {
  const t = body.includes("<") ? (body.match(/<p>Message: ([^<]*)/)?.[1] ?? body.replace(/<style[\s\S]*?<\/style>/g, "").replace(/<[^>]+>/g, " ")) : body;
  return t.replace(/\s+/g, " ").trim().slice(0, 200) || `error ${status}`;
}
