import { useEffect, useState, type PointerEvent as RPointerEvent } from "react";
import { store } from "./Bell";
import { Icon } from "./icons";

// One bot chat in a window above every page: drag the top bar to move it, the corner to resize it.
// The chat itself is the Bot page in an iframe (/bot?float=1&c=…), so it works exactly like the full page.
type Box = { x: number; y: number; w: number; h: number };
const fit = (b: Box): Box => {
  const w = Math.min(Math.max(300, b.w), innerWidth - 16), h = Math.min(Math.max(260, b.h), innerHeight - 16);
  return { w, h, x: Math.min(Math.max(8, b.x), innerWidth - w - 8), y: Math.min(Math.max(8, b.y), innerHeight - h - 8) };
};
const saved = (): Box => {
  try { const b = JSON.parse(store("wa.floatBox") ?? ""); if (b && typeof b.x === "number") return fit(b); } catch { /* none yet */ }
  return fit({ x: innerWidth - 440, y: innerHeight - 600, w: 420, h: 560 });
};

export default function FloatChat() {
  const [cid, setCid] = useState(() => store("wa.float") || "");
  const [box, setBox] = useState(saved);
  const [hid, setHid] = useState(() => store("wa.floatHid") === "1");
  const [popped, setPopped] = useState(false);
  const hide = (v: boolean) => { store("wa.floatHid", v ? "1" : ""); setHid(v); };
  useEffect(() => {
    const on = () => { setCid(store("wa.float") || ""); setBox(saved()); hide(false); };
    const keep = () => setBox((b) => fit(b));
    addEventListener("wa:float", on); addEventListener("resize", keep);
    return () => { removeEventListener("wa:float", on); removeEventListener("resize", keep); };
  }, []);
  useEffect(() => { store("wa.floatBox", JSON.stringify(box)); }, [box]);
  if (!cid || popped) return null;

  // shortcut: one window at a time; floating another chat replaces it
  const drag = (how: "move" | "size") => (e: RPointerEvent) => {
    if ((e.target as HTMLElement).closest("button, a")) return;
    e.preventDefault();
    const x0 = e.clientX, y0 = e.clientY, b0 = box;
    const move = (ev: PointerEvent) => {
      const dx = ev.clientX - x0, dy = ev.clientY - y0;
      setBox(fit(how === "move" ? { ...b0, x: b0.x + dx, y: b0.y + dy } : { ...b0, w: b0.w + dx, h: b0.h + dy }));
    };
    const up = () => { removeEventListener("pointermove", move); removeEventListener("pointerup", up); document.body.classList.remove("resizing"); };
    addEventListener("pointermove", move); addEventListener("pointerup", up); document.body.classList.add("resizing");
  };
  const nudge = (e: React.KeyboardEvent, how: "move" | "size") => {
    const d = { ArrowLeft: [-20, 0], ArrowRight: [20, 0], ArrowUp: [0, -20], ArrowDown: [0, 20] }[e.key];
    if (!d) return;
    e.preventDefault();
    setBox((b) => fit(how === "move" ? { ...b, x: b.x + d[0], y: b.y + d[1] } : { ...b, w: b.w + d[0], h: b.h + d[1] }));
  };
  const close = () => { store("wa.float", ""); setCid(""); };
  // Chrome's Document Picture-in-Picture: an always-on-top window that stays over every tab and app.
  const pip = (window as any).documentPictureInPicture;
  const popOut = async () => {
    const w: Window = await pip.requestWindow({ width: box.w, height: box.h });
    w.document.title = "WA Bot";
    w.document.body.style.cssText = "margin:0;height:100vh;overflow:hidden";
    const f = w.document.createElement("iframe");
    f.src = `${location.origin}/bot?float=1&c=${cid}`; f.title = "WA Bot chat";
    f.style.cssText = "border:0;width:100%;height:100%;display:block";
    w.document.body.append(f);
    setPopped(true);
    w.addEventListener("pagehide", () => setPopped(false));
  };

  // hidden = display:none, so the chat (and an answer still coming) keeps running behind the logo
  return (<>
    {hid && <button className="float-logo" onClick={() => hide(false)} title="Show WA Bot chat" aria-label="Show floating WA Bot chat">
      <img src="/favicon.svg" alt="" /></button>}
    <div className="float-chat" role="dialog" aria-label="Floating WA Bot chat" hidden={hid} style={{ left: box.x, top: box.y, width: box.w, height: box.h }}>
      <div className="float-bar" onPointerDown={drag("move")} tabIndex={0} aria-label="Move window (arrow keys)" onKeyDown={(e) => nudge(e, "move")}>
        <b>WA Bot</b>
        <span className="spacer" />
        {pip && <button className="iconbtn" onClick={popOut} title="Pop out over every tab" aria-label="Pop out over every tab">⧉</button>}
        <button className="iconbtn" onClick={() => hide(true)} title="Hide to logo" aria-label="Hide floating chat">–</button>
        <a className="iconbtn" href={`/bot?c=${cid}`} title="Open on the Bot page" aria-label="Open on the Bot page"><Icon name="external" size={14} /></a>
        <button className="iconbtn" onClick={close} title="Close" aria-label="Close floating chat">×</button>
      </div>
      <iframe key={cid} src={`/bot?float=1&c=${cid}`} title="WA Bot chat" />
      <div className="float-size" onPointerDown={drag("size")} tabIndex={0} role="separator" aria-label="Resize window (arrow keys)"
        onKeyDown={(e) => nudge(e, "size")} />
    </div>
  </>);
}
