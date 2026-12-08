import { el } from "./el.js";
export class View {}
export const div = () => el("div");
export const image = (...a) => el("image", ...a);
const chain = () => new Proxy({}, { get: (_t, p) => (p === "then" ? undefined : () => chain()) });
export const PathBuilder = { fill: chain, stroke: chain };
export const Background = { linear_gradient: (...a) => ({ gradient: a }) };
globalThis.window ??= {};
globalThis.window.paint_path = (...a) => el("path", ...a);
