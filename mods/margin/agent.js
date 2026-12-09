// Margin's view, part: pairing with the agent: its pane, the driver's state.json, the inbox, permission requests and questions.
// Its methods join the Margin class (main.js, mixin in ui.js).
import { props, panes, spaces, focused, run, exec, writeTextFile, shared, setShared } from "herdr";
import { imageOf, lineOf } from "./doc.js";
import { openQuestion, pick, pickTyped, numberKey } from "./view.js";
import { askOf, unread, markSeen } from "./protocol.js";
import { MOD } from "./ui.js";

export class Agent {

  // Herdr's panes and what follows from them, asked once a frame: every
  // card's footer asks self(), agentPane() and driver(). Outside render
  // (handlers, timers) each call asks Herdr afresh.
  once(key, f) {
    const m = this._frame;
    if (!m) return f();
    return key in m ? m[key] : (m[key] = f());
  }
  panes() { return this.once("panes", panes); }

  self() { return this.once("self", () => this.findSelf()); }
  findSelf() {
    const ps = this.panes();
    const mine = ps.filter((p) => p.mod === MOD);
    const known = mine.find((p) => p.pane === this.pane);
    if (known) return known;
    // Mods aren't told their pane, so each Margin names its pane after its
    // document and finds it by that name again after a reload. It never
    // claims a pane named for another document.
    const named = mine.find((p) => p.name === this.file);
    const f = focused();
    const hit = named ?? mine.find((p) => !p.name && p.pane === f?.pane) ?? (mine.length === 1 && !mine[0].name ? mine[0] : null);
    if (!hit) return null;
    this.pane = hit.pane;
    if (hit.name !== this.file) run("pane.rename", { pane: hit.pane, name: this.file });
    return hit;
  }

  // The terminal pane below: the driver's own, found by the terminal id it
  // writes to state.json (Herdr's HC_TERMINAL_ID), or, until it has, the
  // pane that appeared when this view started it. Never any other agent's
  // pane, not even another Claude in the same tab.
  agentPane() { return this.once("agentPane", () => this.findAgentPane()); }
  findAgentPane() {
    const me = this.self();
    if (!me) return null;
    const ps = this.panes().filter((p) => p.tab === me.tab && p.terminal);
    const term = this.drv?.terminal;
    return (term && ps.find((p) => p.terminal === term)) || (this.ownPane && ps.find((p) => p.pane === this.ownPane)) || null;
  }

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
    const was = shared("margin.files") ?? {}, live = new Set(panes().map((p) => p.pane));
    const next = { ...Object.fromEntries(Object.entries(was).filter(([p]) => live.has(p))), [me.pane]: { file: this.file, tab: me.tab } };
    const same = (a, b) => JSON.stringify(Object.entries(a).sort()) === JSON.stringify(Object.entries(b).sort());
    if (!same(next, was)) setShared("margin.files", next);
  }

  // Runs every 600 ms: pairs the pane and keeps the terminal tucked away at
  // first. Sending is the driver's job: it reads the queue from the threads file.
  tick(cx) {
    if (this.reopening) return;
    if (this.imagesChanged) { this.imagesChanged = false; cx.notify(); }
    const me = this.self();
    if (!me) return;
    this.nameTab(me);
    this.publish(me);
    if (this.before && !this.ownPane) {
      const fresh = panes().find((p) => p.tab === me.tab && p.terminal && !this.before.has(p.pane));
      if (fresh) { this.ownPane = fresh.pane; this.before = null; }
      else if (Date.now() - this.startedAt > 10000) this.before = null;
    }
    const cl = this.agentPane();
    // Whenever the pane has the keyboard and no field of ours wants it, the
    // document takes it (zooming or a reload can drop it on the floor).
    if (me.focused && !this.editing && !this.fieldOpen() && !this.handle.is_focused()) this.handle.focus();
    const others = panes().filter((p) => p.tab === me.tab && p.pane !== me.pane);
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
      cx.spawn(async (cx) => { await this.mutate((d) => markSeen(d, seen.id), cx); this.marking = false; cx.notify(); });
    }
    if (this.persistAnchors) { this.persistAnchors = false; cx.spawn(async (cx) => { await this.mutate(() => {}, cx); cx.notify(); }); }
  }

  // Reopen: the same as closing this tab and opening the document again. A
  // fresh view reads the file and threads again, starts a new driver (which
  // resumes the conversation) and lays out as a new tab does. Edits are
  // saved first. The old driver is stopped and waited for before the swap,
  // so the new one can take the document's lock.
  reopen(cx) {
    const me = this.file && this.self();
    if (!me || this.reopening) return;
    if (this.editing && this.dirty) {
      if (this.conflict) { this.banner = "Keep or discard your edits, then reopen."; return; }
      this.save(cx, () => { if (!this.dirty) this.reopen(cx); });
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
      if (this.editing) { this.editor?.release(); this.editor = null; this.editing = false; }
      this.reopen(cx);
      return;
    }
    if (!want) { this.moving = false; this.renameSent = null; return; }
    if (this.renameSent === want || this.editing || this.saving) return;
    this.moving = true; this.renameSent = want;
    this.tell({ type: "rename_ready", name: want });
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
    const img = !reply && imageOf(c.quote), it = img && this.imageFor(img.src);
    return askOf({ doc: this.name, id: c.id, line: lineOf(this.src ?? "", c.start), text, reply, quote: c.quote, images,
      image: img && { path: it.abs ?? img.src, w: it.w, h: it.h, point: c.point } });
  }
}
