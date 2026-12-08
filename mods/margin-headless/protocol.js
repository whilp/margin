// What Margin, its driver and the agent agree on: the threads file beside
// the document, where the driver keeps its state, and the words the agent is
// started with. margin.py and driver.py follow the same rules.
import { oneLine } from "./doc.js";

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

export function claudePrompt(file, script) {
  return [
    `You are paired with a Markdown document the person has open in Herdr's margin view: ${file}`,
    `They read it rendered and comment on passages they select. A comment reaches you as:`,
    `[margin <doc> <id> · line <n>] on "<selected passage>": <their comment>`,
    `or, for a comment on an image or a point in it: [margin <doc> <id> · line <n>] on image <path> (<w>×<h>) at <x>% from the left, <y>% from the top: <their comment>. Look at the image with your Read tool.`,
    `Re-read the document first (they may have edited it), then do what the comment asks: answer it, or change the document with your edit tools.`,
    `Messages without that header come from the person typing to you directly.`,
    `Your final message in the turn is shown to them in the margin next to the passage, so end with a short answer addressed to them: one to three sentences on what you changed or what you think. Light Markdown is fine.`,
    `To start a thread of your own on a passage: python3 ${script} comment ${file} "exact passage" "your note"`,
  ].join("\n");
}

// A margin message as the agent receives it. The bracketed header tells it
// which document and thread; the driver maps the answer by turn, not by text.
export function ask({ doc, id, line, text, reply, quote, image }) {
  const at = `[margin ${doc} ${id} · line ${line}]`, said = oneLine(text, 2000);
  if (reply) return `${at} reply: ${said}`;
  if (image) {
    const size = image.w ? ` (${image.w}×${image.h})` : "";
    const where = image.point ? ` at ${Math.round(image.point.x * 100)}% from the left, ${Math.round(image.point.y * 100)}% from the top` : "";
    return `${at} on image ${image.path}${size}${where}: ${said}`;
  }
  return `${at} on "${oneLine(quote, 400)}": ${said}`;
}
