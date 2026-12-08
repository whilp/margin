// What Margin and Claude agree on: the threads file beside the document
// and the words Claude is started with. margin.py follows the same rules.
import { oneLine } from "./doc.js";

// The threads live beside the document in .<name>.comments.json.
export const sidecarOf = (file) => file.replace(/([^/]+)$/, ".$1.comments.json");

// The threads file; null when it is there but unreadable, so nothing
// overwrites threads someone could still recover.
export const parse = (raw) => {
  if (!raw?.trim()) return { version: 1, comments: [] };
  try { const d = JSON.parse(raw); return Array.isArray(d.comments) ? { version: 1, ...d } : null; } catch { return null; }
};

export function claudePrompt(file, script) {
  return [
    `You are paired with a Markdown document the person has open in Herdr's margin view: ${file}`,
    `They read it rendered and comment on passages they select. A comment reaches you as:`,
    `[margin <doc> <id> · line <n>] on "<selected passage>": <their comment>`,
    `or, for a comment on an image or a point in it: [margin <doc> <id> · line <n>] on image <path> (<w>×<h>) at <x>% from the left, <y>% from the top: <their comment>. Look at the image with your Read tool.`,
    `Re-read the document first (they may have edited it), then do what the comment asks: answer it, or change the document with your edit tools.`,
    `Your final message in the turn is shown to them in the margin next to the passage, so end with a short answer addressed to them: one to three sentences on what you changed or what you think. Light Markdown is fine.`,
    `To start a thread of your own on a passage: python3 ${script} comment ${file} "exact passage" "your note"`,
  ].join("\n");
}

// A margin message as Claude receives it. The bracketed header is how the
// answer is found again in the transcript (margin.py answers).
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
