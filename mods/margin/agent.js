// Margin's view, part: pairing with the agent: its pane, the driver's state.json, the inbox, permission requests and questions.
// Its methods join the Margin class (main.js, mixin in ui.js).
import { props, panes, spaces, focused, run, exec, writeTextFile, shared, setShared } from "herdr";
import { imageOf, lineOf, askContext } from "./doc.js";
import { openQuestion, pick, pickTyped, numberKey } from "./view.js";
import { askOf, unread, markSeen } from "./protocol.js";
import { findSelf, findAgentPane, liveFiles } from "./panes.js";
import { MOD } from "./ui.js";

export class Agent {

  // Herdr's panes and what follows from them, asked once a frame (and once
  // a tick): every card's footer asks self(), agentPane() and driver().
  // Elsewhere (handlers, other timers) each call asks Herdr afresh.
  once(key, f) {
    const m = this._frame;
    if (!m) return f();
    return key in m ? m[key] : (m[key] = f());
  }
  panes() { return this.once("panes", panes); }

  // This view's pane (panes.js findSelf), named after its document.
  self() {
    return this.once("self", () => {
      const got = findSelf(this.panes(), { mod: MOD, pane: this.pane, file: this.file, focused: focused()?.pane });
      if (!got) return null;
      this.pane = got.hit.pane;
      if (got.rename) run("pane.rename", { pane: got.hit.pane, name: this.file });
      return got.hit;
    });
  }

  // The terminal pane below: the driver's own (panes.js findAgentPane).
  agentPane() { return this.once("agentPane", () => findAgentPane(this.panes(), this.self(), this.drv?.terminal, this.ownPane)); }

  // What the driver says it is doing (state.json), while its pane is there.
  driver() { return this.agentPane() && this.drv?.pid ? this.drv : null; }

  // The agent's name from the driver, kept after it stops; before any
  // driver has said, the backend this tab asks for (claude by default).
  agentName() {
    if (this.drv?.backend) this.lastName = this.drv.backend;
    const asked = props()?.backend || "claude";
    return this.lastName ?? asked[0].toUpperCase() + asked.slice(1);
  }

  // Every permission request the driver waits on, oldest first.
  perms() { return this.drv?.permissions ?? []; }

  // pane.split has no folder: the driver starts beside the document. The
  // driver keeps each backend's conversation id in the threads file, so the
  // conversation survives restarts.
  // FORCE: start even within 8 s of the last start (the driver that
  // started then has died, so there is nothing to race).
  startAgent(cx, force = false) {
    const me = this.self();
    // Starting twice would race two drivers for one session (the driver's
    // lock turns the second away, but not before it shows up).
    if (!me || (!force && Date.now() - (this.startedAt ?? 0) < 8000)) return;
    this.startedAt = Date.now();
    this.before = new Set(panes().filter((p) => p.tab === me.tab).map((p) => p.pane));
    const extra = props()?.agent_args ?? [];
    const mode = props()?.permission_mode;
    const backend = props()?.backend;
    const allow = (props()?.allow ?? []).flatMap((c) => ["--allow", String(c)]);
    const argv = ["sh", "-c", 'cd "$0" && exec python3 -B "$@"', this.dir, `${this.home}/driver.py`, this.file,
      "--channel", this.channel, "--script", this.script,
      ...(mode ? ["--mode", mode] : []), ...(backend ? ["--backend", backend] : []), ...allow, ...(extra.length ? ["--", ...extra] : [])];
    run("pane.split", { pane: me.pane, direction: "down", argv });
    // The first start tucks the terminal away at once, so it never shows
    // before the document; tick() opens it again if the driver starts blocked.
    if (!this.tucked) {
      this.tucked = true; this.tuckCheck = true;
      if (!me.zoomed) run("pane.zoom", { pane: me.pane });
    }
    cx.notify();
  }

  // The mod talks to the driver by dropping a file in its inbox.
  tell(msg) {
    const name = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}.json`;
    writeTextFile(`${this.channel}/inbox/${name}`, JSON.stringify(msg), null).catch(() => { this.banner = "Couldn’t reach the terminal below; is it running?"; });
  }

  // Answers one request; ANSWERS for a question: { question: label }.
  permit(p, decision, answers) {
    if (!p || this.answered.has(p.id)) return;
    this.tell({ type: "permission", id: p.id, decision, ...(answers ? { answers } : {}) });
    this.answered.add(p.id);
  }

  // y a d in the document: the oldest request, once it has been on screen
  // long enough to read (a key already on its way never answers it).
  permitKey(decision) {
    const p = this.driver() && this.perms().find((x) => !this.answered.has(x.id));
    if (!p || Date.now() - (this.seenAt[p.id] ?? Date.now()) < 400) return;
    if (p.questions?.length && decision !== "deny") return;   // a question needs its answer: click it
    if (decision === "always" && !p.always) return;
    this.permit(p, decision);
  }

  // A choice on a question card. Single-choice questions take one click;
  // the request goes once every question has an answer.
  // A multi-choice question is answered once its Done is pressed.
  pickAnswer(p, q, label) {
    pick(this.picks[p.id] ??= {}, q, label);
    if (!q.multi) this.sendIfAnswered(p);
  }

  finishMulti(p, q) {
    const got = this.picks[p.id] ??= {};
    got[q.question] ??= [];
    (this.multiDone[p.id] ??= new Set()).add(q.question);
    this.sendIfAnswered(p);
  }

  // The question the number keys answer: the first one still open.
  openQuestion(p) { return openQuestion(p.questions, this.picks[p.id], this.multiDone[p.id]); }

  // A question that takes the person's own words: they go back like a label.
  typeAnswer(p, q) {
    this.otherFor = { id: p.id, question: q.question };
    this.other.set_value("");
    this.other.set_masked(Boolean(q.secret));
    this.other.focus();
  }

  submitOther() {
    const text = this.other.value().trim(), f = this.otherFor;
    const p = f && this.perms().find((x) => x.id === f.id), q = p?.questions?.find((x) => x.question === f.question);
    if (!text || !q) return;
    this.otherFor = null; this.other.set_value(""); this.handle.focus();
    pickTyped(this.picks[p.id] ??= {}, q, text);   // on a multi-choice question one more pick; Done still sends
    if (!q.multi) this.sendIfAnswered(p);
  }

  sendIfAnswered(p) { if (!this.openQuestion(p)) this.permit(p, "allow", this.picks[p.id] ?? {}); }

  // 1–9 in the document, like the terminal: an option of the oldest
  // request's open question; on a multi-choice one, the number after the
  // last option is Done.
  answerKey(n) {
    const p = this.driver() && this.perms().find((x) => !this.answered.has(x.id));
    if (!p?.questions?.length || Date.now() - (this.seenAt[p.id] ?? Date.now()) < 400) return;
    const q = this.openQuestion(p);
    if (!q) return;
    const k = numberKey(q, n);
    if (k?.pick !== undefined) this.pickAnswer(p, q, k.pick);
    else if (k?.type) this.typeAnswer(p, q);
    else if (k?.done) this.finishMulti(p, q);
  }

  toggleTerminal(cx) {
    const me = this.self(), cl = this.agentPane();
    if (!me) return;
    if (!cl) { this.startAgent(cx); return; }
    if (me.zoomed) this.openTerminal();
    else { run("pane.zoom", { pane: me.pane }); run("pane.focus", { pane: me.pane }); }
  }

  // Each time the terminal opens, the document gets about two thirds of the
  // height: measured once the pane is unzoomed, so it holds after reloads
  // and after someone drags the divider somewhere silly.
  fitNow(h) {
    const me = this.self();
    if (!this.wantFit || !this.height || !me || me.zoomed) return;
    if (Date.now() - this.wantFit > 3000) { this.wantFit = 0; return; }
    this.wantFit = 0;
    const delta = Math.round(this.height * 0.68 - h);
    if (Math.abs(delta) > 24) run("pane.resize", { pane: me.pane, direction: delta > 0 ? "down" : "up", px: Math.abs(delta) });
  }

  openTerminal() {
    const me = this.self(), cl = this.agentPane();
    if (!me || !cl) return;
    if (me.zoomed) { this.wantFit = Date.now(); run("pane.zoom", { pane: me.pane }); }
    run("pane.focus", { pane: cl.pane });
  }

  // The agent's own TUI, on the same conversation, in the pane below.
  handOff(cx) {
    if (!this.driver()) { this.startAgent(cx); return; }
    this.tell({ type: "tui" });
    this.openTerminal();
  }

  // Which file each Margin pane shows, in shared "margin.files" ({pane:
  // {file, tab}}), so another mod (a picker) can go to a document already
  // open instead of opening it twice. Panes that are gone drop out.
  publish(me) {
    const next = liveFiles(shared("margin.files"), new Set(this.panes().map((p) => p.pane)), me, this.file);
    if (next) setShared("margin.files", next);
  }

  // Runs every 600 ms: pairs the pane and keeps the terminal tucked away at
  // first. Sending is the driver's job: it reads the queue from the threads file.
  // Herdr's panes are asked once a tick, as once a frame.
  tick(cx) {
    if (this.reopening) return;
    this._frame = {};
    try { this.tock(cx); } finally { this._frame = null; }
  }

  tock(cx) {
    if (this.imagesChanged) { this.imagesChanged = false; cx.notify(); }
    const me = this.self();
    if (!me) return;
    this.nameTab(me);
    this.publish(me);
    if (this.before && !this.ownPane) {
      const fresh = this.panes().find((p) => p.tab === me.tab && p.terminal && !this.before.has(p.pane));
      if (fresh) { this.ownPane = fresh.pane; this.before = null; }
      else if (Date.now() - this.startedAt > 10000) this.before = null;
    }
    const cl = this.agentPane();
    // Whenever the pane has the keyboard and no field of ours wants it, the
    // document takes it (zooming or a reload can drop it on the floor).
    if (me.focused && !this.editing && !this.fieldOpen() && !this.handle.is_focused()) this.handle.focus();
    const others = this.panes().filter((p) => p.tab === me.tab && p.pane !== me.pane);
    if (!cl && !others.length && !this.autostarted) { this.autostarted = true; this.startAgent(cx); }
    if (cl && this.tuckCheck) {
      this.tuckCheck = false;
      if (me.zoomed && cl.status === "blocked") this.openTerminal();
    }
    this.follow(cx);
    if (this.drv?.pid && Date.now() - (this.pidCheckedAt ?? 0) > 2500) this.checkDriver(cl, cx);
    if (this.ownPane && !cl && !this.drv) this.ownPane = null;   // its pane closed before the driver said anything
    if (this.editing && this.dirty && !this.saving && !this.conflict && Date.now() - this.editedAt > 700) this.save(cx);
    // An unread thread of the agent's that is open now is read.
    const seen = this.open && this.data.comments.find((c) => c.id === this.open);
    if (unread(seen) && !this.folded(seen) && !this.marking) {
      this.marking = true;
      this.change((d) => markSeen(d, seen.id), cx, () => { this.marking = false; });
    }
    if (this.persistAnchors) { this.persistAnchors = false; this.change(() => {}, cx); }
  }

  // Reopen: the same as closing this tab and opening the document again. A
  // fresh view reads the file and threads again, starts a new driver (which
  // resumes the conversation) and lays out as a new tab does. Edits are
  // saved first. The old driver is stopped and waited for before the swap,
  // so the new one can take the document's lock.
  // MOVED: the document moved (follow), so the view must go, open box or not.
  reopen(cx, moved = false) {
    const me = this.file && this.self();
    if (!me || this.reopening) return;
    // Words in an open comment or reply box would be lost with the view: say so instead.
    if (this.boxHolds() && !moved) { this.banner = "Send or cancel the comment you’re writing, then reopen."; return; }
    if (this.editing && this.dirty) {
      if (this.conflict) { this.banner = "Keep or discard your edits, then reopen."; return; }
      this.save(cx, (cx) => { if (!this.dirty) this.reopen(cx); });
      return;
    }
    this.reopening = true;
    const sp = spaces().find((x) => x.tabs.some((tb) => tb.id === me.tab));
    const tab = sp?.tabs.find((tb) => tb.id === me.tab);
    const pid = this.drv?.pid;
    cx.spawn(async (cx) => {
      if (pid) {
        await exec("kill", [String(pid)]).catch(() => null);
        for (let i = 0; i < 40; i++) {
          const r = await exec("kill", ["-0", String(pid)]).catch(() => null);
          if (!r || r.code !== 0) break;
          await new Promise((ok) => cx.timer.after(150, ok));
        }
      }
      const keep = tab?.named && tab.name !== this.oldName;
      run("tab.new", { ...(sp ? { space: sp.id } : {}), ...(keep ? { name: tab.name } : {}), mod: MOD, props: { ...(props() ?? {}), file: this.file } });
      if (tab) run("tab.move", { index: tab.index });
      run("tab.close", { id: me.tab, confirmed: true });
    });
  }

  // The backend renames the document (state.json's rename: a file name).
  // Once the person is not editing it (a heading typed there may rename it
  // as they type), the driver may move it; then this tab
  // reopens on the new path (state.json's moved), so the tab, its props and
  // the next driver all name the new file.
  follow(cx) {
    const want = this.drv?.rename, moved = this.drv?.moved;
    if (moved && moved !== this.file && !this.reopening) {
      if (!this.self()) return;          // found by the old name: before the name changes
      this.oldName = this.name.replace(/\.(md|markdown)$/i, "");   // a tab called after the document takes the new name
      this.file = moved; this.moving = false;
      if (this.editing) this.closeEditor(cx);
      this.reopen(cx, true);
      return;
    }
    if (!want) { this.moving = false; this.renameSent = null; return; }
    if (this.renameSent === want || this.editing || this.saving || this.boxHolds()) return;
    this.moving = true; this.renameSent = want;
    this.tell({ type: "rename_ready", name: want });
  }

  // An open comment or reply box holds words or pictures the person hasn't
  // sent. The quote a selection filled the comment box with is not theirs.
  boxHolds() {
    const typed = this.draft.value().trim() && this.draft.value() !== this.autoQuote;
    return Boolean((this.composing && (typed || this.attach.draft.length))
      || (this.replyTo && (this.reply.value().trim() || this.attach.reply.length)));
  }

  // The tab goes by the document's name, not the agent's (Herdr names an
  // unnamed tab for the agent in it). A name someone gave it stays.
  nameTab(me) {
    if (this.tabNamed === me.tab) return;
    const tab = spaces().flatMap((sp) => sp.tabs).find((x) => x.id === me.tab);
    if (!tab) return;
    this.tabNamed = me.tab;
    if (!tab.named) run("tab.rename", { id: me.tab, name: this.name.replace(/\.(md|markdown)$/i, "") });
  }

  // A driver that is gone. If its pane went with it, the person closed
  // the terminal: that is stopped, not crashed, and stays stopped until
  // they press t. A driver killed outright leaves its pane behind as a
  // shell, still showing its last status to Herdr: close that and start a
  // fresh driver, which recovers the comment it was answering.
  checkDriver(cl, cx) {
    this.pidCheckedAt = Date.now();
    const pid = this.drv.pid;
    if (this.deadPid === pid) return;
    cx.spawn(async (cx) => {
      const r = await exec("kill", ["-0", String(pid)]).catch(() => null);
      if (!r || r.code === 0 || this.drv?.pid !== pid) return;
      this.deadPid = pid;
      this.drv = null;
      if (!cl) { this.ownPane = null; cx.notify(); return; }
      run("pane.close", { pane: cl.pane });
      this.ownPane = null;
      if (Date.now() - (this.restartedAt ?? 0) > 30000) {
        this.restartedAt = Date.now();
        cx.timer.after(800, (cx) => this.startAgent(cx, true));
      } else this.banner = `${this.agentName()}'s terminal keeps stopping; press t to start it again.`;
      cx.notify();
    });
  }

  // What the driver hands the agent: the comment as data. The backend
  // words it for its agent.
  message(c, text, reply, images) {
    const b = this.blocks?.[this.blockAt(c.at)] ?? { start: 0, text: this.src ?? "" };
    const img = !reply && imageOf(b.text), it = img && this.imageFor(img.src);
    return askOf({ doc: this.name, id: c.id, line: lineOf(this.src ?? "", c.at), text, reply, ...(reply ? {} : askContext(b, c.at)), images,
      image: img && { path: it.abs ?? img.src, w: it.w, h: it.h, point: c.point } });
  }
}
