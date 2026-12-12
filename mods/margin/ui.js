// What Margin's parts share: its name, fonts, sizes, and paths made once.
import { PathBuilder, div } from "gpui-kit";
import { settings } from "herdr";
// This mod's own name: its folder, layout, keys and data all go by it, so it
// installs beside the original Margin without touching it.
export const MOD = "margin";
// Prints the file a path names, if one is there ("~/" is the home folder).
export const SH_FILE = 'case $1 in "~/"*) set -- "$HOME/${1#"~/"}";; esac; test -f "$1" && printf %s "$1"';
// Margin's own fonts (in fonts/), in every layout: the main layout's are Geist
// and the person's terminal font. Sans for the text, Mono for code and keys.
export const SANS = "IBM Plex Sans";
export const MONO = "IBM Plex Mono";
// Herdr's editor keeps room around its text: 6px on the left, about 40px on
// the right. An editor widens by that much, so its text starts and wraps
// where the reading view's does.
export const EDITOR_INSET = { left: 6, right: 40 };
let FILL = null;
// A path that fills its box (a table's fade), made once.
export const fillPath = () => (FILL ??= PathBuilder.fill().move_to("0%", "0%").line_to("100%", "0%").line_to("100%", "100%").line_to("0%", "100%").close().build());
// The context donut's arc for STEP fortieths of a turn, clockwise from the
// top (40: the whole ring, its track), made once per step.
const RINGS = new Map();
export function ringPath(step) {
  if (!RINGS.has(step)) {
    const pc = (v) => `${+v.toFixed(2)}%`, r = 36, at = (f) => [pc(50 + r * Math.sin(2 * Math.PI * f)), pc(50 - r * Math.cos(2 * Math.PI * f))];
    let b = PathBuilder.stroke(2.5).move_to("50%", pc(50 - r));
    if (step >= 40) b = b.arc_to(pc(r), pc(r), 0, false, true, "50%", pc(50 + r)).arc_to(pc(r), pc(r), 0, false, true, "50%", pc(50 - r));
    else b = b.arc_to(pc(r), pc(r), 0, step > 20, true, ...at(step / 40));
    RINGS.set(step, b.build());
  }
  return RINGS.get(step);
}
// Herdr's zoom: sizes from on_size_change are zoomed, Margin's own are not.
export const herdrZoom = () => Number(settings()?.zoom ?? 1) || 1;
export const LONG_ANSWER = 600;   // characters: an answer longer than this folds behind "Show more"
export const LONG_HEIGHT = 160;   // how much of a folded answer shows (about eight lines)

// Words to click: dim (or COLOR), the foreground under the pointer; a
// click runs ON(cx) and redraws.
export const link = (t, id, label, on, color) => div().id(id).cursor_pointer().text_color(color ?? t.dim).hover((s) => s.text_color(t.foreground))
  .on_click((_e, cx) => { on(cx); cx.notify(); }).child(label);

// Copies the methods of each class in PARTS onto TARGET's prototype: the
// view is one class, written in several files by concern.
export function mixin(target, ...parts) {
  for (const part of parts) for (const k of Object.getOwnPropertyNames(part.prototype))
    if (k !== "constructor") Object.defineProperty(target.prototype, k, Object.getOwnPropertyDescriptor(part.prototype, k));
}
