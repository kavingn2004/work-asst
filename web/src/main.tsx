import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import Bot from "./Bot";
import { store } from "./Bell";
import "./styles.css";

// ?float=1: one chat alone, shown inside the floating chat window (an iframe) on every page
const float = new URLSearchParams(location.search).has("float");
// the desktop logo's chat window (scripts/desk.py) tags its user agent: the full Bot page, chat list and all, without the app around it
const desk = navigator.userAgent.includes("WADesk");
if (float || desk) {
  const t = store("wa-theme");
  if (t) document.documentElement.dataset.theme = t;
  document.body.classList.add("in-float");
}
createRoot(document.getElementById("root")!).render(<StrictMode>{float ? <Bot embedded /> : desk ? <Bot desk /> : <App />}</StrictMode>);
