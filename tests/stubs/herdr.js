// A stand-in for Herdr's mod API: files live in memory (fs), and tests set
// the props, panes, theme and settings the view reads.
export const fs = new Map();
export const sent = [];          // commands run: [name, args]
export const state = { props: {}, panes: [], spaces: [], theme: null, settings: {}, shared: {}, checking: false };
const DARK = { background: "#1e1e1e", foreground: "#e0e0e0", accent: "#0088ff", muted: "#888888", dim: "#666666", border: "#333333",
  surface: "#222222", raised: "#2a2a2a", popover: "#2a2a2a", hover: "#2a2a2a", input: "#444444", blocked: "#ffaa00", working: "#00aaff",
  done: "#00cc66", idle: "#666666", ansi1: "#ff5555", ansi2: "#55ff55", ansi4: "#5555ff", ansi5: "#ff55ff", ansi6: "#55ffff" };
export const props = () => state.props;
export const panes = () => state.panes;
export const spaces = () => state.spaces;
export const focused = () => null;
export const theme = () => state.theme ?? DARK;
export const settings = () => state.settings;
export const appHome = () => "/app";
export const checking = () => state.checking;
export const shared = (k) => state.shared[k];
export const setShared = (k, v) => { state.shared[k] = v; };
export const run = async (name, args) => { sent.push([name, args]); return null; };
export const exec = async (...a) => (state.exec ? state.exec(...a) : { code: 1, stdout: "", stderr: "" });
export const readTextFile = async (path) => (fs.has(path) ? fs.get(path) : null);
export const writeTextFile = async (path, text, expected) => {
  const cur = fs.has(path) ? fs.get(path) : null;
  if (cur !== expected) throw new Error("stale");
  fs.set(path, text);
  return null;
};
export const watchFolder = () => new Promise(() => {});
export const nextCommand = () => new Promise(() => {});
export const pickFiles = async () => null;
