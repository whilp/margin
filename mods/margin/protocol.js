// What Margin and its driver agree on: the threads file beside the
// document, where the driver keeps its state, and the shape of a comment
// handed to the agent. margin.py and driver.py follow the same rules;
// PROTOCOL.md lists every field.

// The threads live beside the document in .<name>.comments.json.
export const sidecarOf = (file) => file.replace(/([^/]+)$/, ".$1.comments.json");

// The threads file; null when it is there but unreadable, so nothing
// overwrites threads someone could still recover.
export const parse = (raw) => {
  if (!raw?.trim()) return { version: 1, comments: [] };
  try { const d = JSON.parse(raw); return Array.isArray(d.comments) ? { version: 1, ...d } : null; } catch { return null; }
};

// The driver's channel (state.json out, inbox/ in): one folder per document
// under the mod's data folder, named for the document and a hash of its path.
export function channelOf(root, file) {
  let h = 0x811c9dc5;
  for (let i = 0; i < file.length; i++) { h ^= file.charCodeAt(i); h = Math.imul(h, 0x01000193) >>> 0; }
  const base = file.split("/").pop().replace(/[^\w.-]+/g, "_").slice(0, 40);
  return `${root}/${base}-${h.toString(16).padStart(8, "0")}`;
}

// A comment as the driver hands it to the agent: data, never worded for one
// agent. The backend (backend_claude.py for Claude) words it. The driver
// maps the answer by turn id, not by text.
// Text and quote stay whole: cutting or reflowing them is wording.
export function askOf({ doc, id, line, text, reply, quote, image }) {
  const a = { kind: reply ? "reply" : "comment", doc, id, line, text };
  if (!reply) a.quote = quote ?? "";
  if (!reply && image) {
    a.image = { path: image.path };
    if (image.w) { a.image.w = image.w; a.image.h = image.h; }
    if (image.point) a.image.point = { x: image.point.x, y: image.point.y };
  }
  return a;
}

// Who wrote a thread message. Agents write who "agent" with their name;
// threads from before that say who "claude". A person other than you (in a
// thread a backend brought in from elsewhere) is who "you" with a name.
export const fromAgent = (m) => m?.who === "agent" || m?.who === "claude";
export const authorOf = (m) => (fromAgent(m) ? m.agent ?? (m.who === "claude" ? "Claude" : "Agent") : m?.name ?? "You");

// A permission request's preview (state.json, see backend.py) as lines for
// the margin card: a diff as "- old" / "+ new", a command or text as is.
export function previewLines(p, max = 10) {
  const pv = p?.preview;
  let text = "";
  if (pv?.kind === "diff") text = pv.whole ? pv.pairs.map(([, n]) => n).join("") : pv.pairs.map(([o, n]) => `- ${o}\n+ ${n}`).join("\n");
  else if (pv?.text) text = String(pv.text);
  return text ? text.slice(0, 600).split("\n").slice(0, max) : [];
}
