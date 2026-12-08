// Margin's notifications: Herdr's own toast, except that "Claude needs you"
// and "Claude finished" about the agent of a Margin tab you are in say
// nothing. That tab already shows it (the header, the card in the thread),
// and the toast would sit over the terminal's footer or the gutter.
// The layout picks this mod with "toast": "margin-toast".

import { View, div, image } from "gpui-kit";
import { v_flex, h_flex } from "gpui-base";
import { props, closeOverlay, run, theme, panes } from "herdr";

const DOT = { error: "blocked", warning: "working", success: "done", info: "accent" };

// The notification is about the agent of a Margin tab the person is in.
export function seenInMargin(p, ps) {
  const term = p?.action?.name === "agent.focus" ? p.action.args?.terminal : null;
  const tab = term && ps.find((x) => x.terminal === term)?.tab;
  if (!tab) return false;
  const here = ps.filter((x) => x.tab === tab);
  return here.some((x) => x.mod === "margin") && here.some((x) => x.focused);
}

export default class Toast extends View {
  render(cx) {
    const t = theme();
    const p = props() ?? {};
    if (seenInMargin(p, panes())) {
      if (!this.closed) { this.closed = true; closeOverlay(p.overlay); }
      return div();
    }
    const text = (value) => p.fitHeight ? div().child(value) : div().truncate().child(String(value).split("\n", 1)[0]);
    return h_flex()
      .id("toast")
      .when(p.fitHeight, (el) => el.w_full().min_h(70).flex_none().py(12))
      .when(!p.fitHeight, (el) => el.size_full())
      .px(18).gap(12).items_center()
      .bg(t.popover).cursor_pointer().hover((s) => s.bg(t.hover))
      .on_click(() => {
        if (p.action?.name) run(p.action.name, p.action.args ?? {});
        closeOverlay(p.overlay);
      })
      .child(p.icon ? image(p.icon).w(18).h(18).flex_none() : div().size(8).rounded(4).flex_none().bg(t[DOT[p.level] ?? "accent"]))
      .child(v_flex().flex_1().overflow_hidden()
        .child(text(p.title ?? "").font_semibold().text_size(13).text_color(t.foreground))
        .when(Boolean(p.body), (el) => el.child(text(p.body).text_size(12).text_color(t.muted))));
  }
}
