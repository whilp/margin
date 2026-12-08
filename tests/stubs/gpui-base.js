import { el } from "./el.js";
export const v_flex = () => el("v_flex");
export const h_flex = () => el("h_flex");
export const TextView = { markdown: (id, md) => el("markdown", id, md), plain: (id, s) => el("markdown", id, s) };
// A text field's state: its value, selection and handlers.
function field(opts = {}) {
  const f = { opts, val: "", sel: { start: 0, end: 0 }, handlers: {}, focused: false, masked: false };
  const api = {
    value: () => f.val, set_value: (v) => { f.val = v; f.sel = { start: v.length, end: v.length }; },
    on: (ev, fn) => { (f.handlers[ev] ??= []).push(fn); },
    emit: (ev, e, cx) => (f.handlers[ev] ?? []).forEach((fn) => fn(e ?? {}, cx)),
    focus: () => { f.focused = true; }, blur: () => { f.focused = false; }, is_focused: () => f.focused,
    selected_range: () => f.sel, set_selected_range: (s, e) => { f.sel = typeof s === "object" ? s : { start: s, end: e }; },
    set_masked: (m) => { f.masked = m; }, content: () => ({ text: f.val, tokens: [] }), state: f,
  };
  return new Proxy(api, { get: (t, p) => (p in t ? t[p] : p === "then" ? undefined : () => undefined) });
}
export const TextareaState = { new: field };
export const InputState = { new: field };
export const EditorState = { new: field };
const component = (kind) => Object.assign((...a) => el(kind, ...a), { new: (...a) => el(kind, ...a) });
export const Textarea = component("textarea");
export const Input = component("input");
export const Editor = component("editor");
export const ScrollHandle = {
  new: () => {
    const s = { y: 0, vh: 800, items: [] };
    return { offset: () => ({ x: 0, y: -s.y }), viewport_size: () => ({ width: 1200, height: s.vh }), scroll_to_item: (i) => s.items.push(i),
      set_offset: () => {}, state: s };
  },
};
