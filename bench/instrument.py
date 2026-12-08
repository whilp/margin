import sys
p=sys.argv[1]; s=open(p).read()
def rep(a,b):
    global s
    assert s.count(a)==1, a[:50]; s=s.replace(a,b)
rep('''    this.file = props()?.file ?? null;''','''    if (props()?.bench) cx.timer.after(8000, (cx) => { this.benchLeft = 200; this.benchJS = 0; this.benchDoc = 0; globalThis.rowRenders = 0; console.log("BENCH START"); this.benchStep(cx); });
    this.file = props()?.file ?? null;''')
notify = 'this.changed(cx)' if 'changed(cx) {' in s else 'cx.notify()'
rep('''  render(cx) {
    const t = theme();''','''  benchStep(cx) {
    this.benchN = (this.benchN ?? 0) + 1;
    if (props().bench === "hover") this.hover = this.benchN % 2 ? (this.data.comments[0]?.id ?? null) : null;
    if (props().bench === "sel") { const b = this.blocks[(this.benchN * 7) % this.blocks.length]; this.sel = { start: b.start, end: Math.min(b.end, b.start + 20), quote: "x" }; }
    ''' + notify + ''';
  }
  render(cx) {
    const r0 = Date.now(); this.docMs = 0;
    const out = this.render0(cx);
    if (this.benchLeft) {
      this.benchJS += Date.now() - r0; this.benchDoc += this.docMs;
      cx.timer.after(0, (cx) => { if (--this.benchLeft > 0) this.benchStep(cx); else console.log("BENCH RESULT margin", props().bench, "renderJS avg", (this.benchJS / 200).toFixed(2), "docView avg", (this.benchDoc / 200).toFixed(2), "rowRenders", globalThis.rowRenders ?? "-"); });
    }
    return out;
  }
  render0(cx) {
    const t = theme();''')
rep('''  docView(t) {
    const zoom''','''  docView(t) { const d0 = Date.now(); const r = this.docView0(t); this.docMs += Date.now() - d0; return r; }
  docView0(t) {
    const zoom''')
rep('''.child(div().child("? lists every key."))''','''.child(div().child("? lists every key." + (this.benchN ?? "")))''')
if 'render(_cx) { return this.p.owner.rowEl' in s:
    rep('render(_cx) { return this.p.owner.rowEl(this.p.i, theme()); }','render(_cx) { globalThis.rowRenders = (globalThis.rowRenders ?? 0) + 1; const r0 = Date.now(); const el = this.p.owner.rowEl(this.p.i, theme()); if (this.p.owner.benchLeft) this.p.owner.benchJS += Date.now() - r0; return el; }')
open(p,'w').write(s)
