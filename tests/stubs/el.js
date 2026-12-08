// A stand-in for gpui's elements: every builder method returns the element,
// so any chain the view writes works. It keeps what tests look at: its id,
// children, text, Markdown, handlers, and the calls made on it.
const SPECIAL = new Set(["id", "child", "children", "when", "text", "md"]);
// Fields the view reads off what it built (docView's rows): an element has none.
const DATA = new Set(["then", "spacer", "idv"]);
export function el(kind, ...args) {
  const node = { kind, args, kids: [], on: {}, calls: [] };
  const proxy = new Proxy(node, {
    get(target, prop) {
      if (prop in target && !SPECIAL.has(prop)) return target[prop];
      if (typeof prop === "symbol") return undefined;
      if (DATA.has(prop)) return undefined;             // not a promise, not a spacer row
      return (...a) => {
        if (prop === "id") target.idv = a[0];
        else if (prop === "child") { if (a[0] !== null && a[0] !== undefined && a[0] !== false) target.kids.push(a[0]); }
        else if (prop === "children") target.kids.push(...(a[0] ?? []).filter((x) => x !== null && x !== undefined && x !== false));
        else if (prop === "when") return a[0] ? a[1](proxy) : proxy;
        else if (prop.startsWith("on_") || prop === "hover") { const fn = a.findLast((x) => typeof x === "function"); if (fn) target.on[prop] = fn; }
        target.calls.push([prop, a]);
        return proxy;
      };
    },
  });
  return proxy;
}
// Every element in TREE, depth first.
export function* walk(tree) {
  if (!tree || typeof tree !== "object" || !tree.kids) return;
  yield tree;
  for (const k of tree.kids) yield* walk(k);
}
// The text TREE shows: strings, and the Markdown of text views.
export function textOf(tree) {
  const out = [];
  const go = (n) => {
    if (typeof n === "string" || typeof n === "number") { out.push(String(n)); return; }
    if (!n?.kids) return;
    if (n.kind === "markdown") out.push(n.args[1]);
    n.kids.forEach(go);
  };
  go(tree);
  return out.join(" ");
}
export const byId = (tree, id) => [...walk(tree)].find((n) => n.idv === id) ?? null;
