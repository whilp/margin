// Margin's adapter for Claude Code: loaded with --plugin-dir into the Claude
// that Margin starts below a document (MARGIN_DOC names it). It hands each
// comment Margin queues to Claude as a turn of its own, and writes back how
// that turn ended, its final message and the text it wrote into the document.
// Everything goes through two files beside the document (see channel.js).
import type { Register, EngineInterface, RenderElement } from 'claude-code'
import {
  threadsOf, agentOf, parseThreads, parseAgent, waiting, headOf, outcome, changed, prune, openCount,
} from './channel.js'

// The Claude Code release this adapter was written and tested against. The
// plugin API is early access and moves between releases.
const TESTED = '2.1.335'
const EDITS = new Set(['Edit', 'Write'])
const TOOL = 'mcp__margin__comment'

type Ask = { key: string; text: string; head: string; at: number; turnId?: string; before?: string | null; edits: string[]; mixed?: boolean }

const brief = (doc: string) => [
  `You are paired with a Markdown document the person has open in Margin, a review view in the Herdr app: ${doc}`,
  `They read it rendered and comment on passages they select. Their comments reach you as their own messages:`,
  `[margin <doc> <id> · line <n>] on "<selected passage>": <their comment>`,
  `[margin <doc> <id> · line <n>] reply: <their reply in that thread>`,
  `[margin <doc> <id> · line <n>] on image <path> (<w>×<h>) at <x>% from the left, <y>% from the top: <comment> (look at the image with your Read tool)`,
  `Re-read the document first (they may have edited it), then do what the comment asks: answer it, or change the document with your edit tools.`,
  `Your final message of the turn is shown in the margin next to the passage, so end with a short answer addressed to them: one to three sentences on what you changed or what you think. Light Markdown is fine.`,
  `To raise something yourself, start a thread on a passage with the ${TOOL} tool. Messages without the [margin ...] head are the person typing to you in the terminal directly; answer those as usual.`,
].join('\n')

let doc: string | undefined
let agent = parseAgent(null)
let ask: Ask | null = null       // the comment whose turn is queued or running
let seen = ''                    // the threads file's size and time when last read
let saving: Promise<void> = Promise.resolve()

async function read($: EngineInterface, path: string): Promise<string | null> {
  try { return await $.fs.read(path) as string } catch { return null }
}

// The agent file is ours alone; writes go one at a time, through a rename,
// so Margin never reads half of one.
function save($: EngineInterface) {
  saving = saving.then(async () => {
    const path = agentOf(doc!), tmp = `${path}.${Date.now()}.tmp`
    await $.fs.write(tmp, JSON.stringify(agent, null, 2) + '\n')
    await $.fs.rename(tmp, path)
  }).catch(err => { $.ui.log(`margin: couldn't write ${agentOf(doc!)}: ${err}`) })
  return saving
}

function record($: EngineInterface, key: string, rec: { state: string } & Record<string, unknown>) {
  agent.asks[key] = { ...rec, at: Date.now() }
  return save($)
}

// Hands Claude the oldest comment it hasn't seen, one turn at a time. The
// prompt is the person's own words, so it goes in as theirs (asUser), and
// it waits for Claude to be idle, behind anything typed in the terminal.
async function pump($: EngineInterface) {
  if (!doc || ask || agent.agent.stopped) return
  const threads = parseThreads(await read($, threadsOf(doc)))
  showStatus($, statusLine(threads))
  const next = waiting(threads, agent)[0]
  if (!next || ask) return
  ask = { key: next.key, text: next.text, head: headOf(next.text), at: Date.now(), edits: [] }
  await record($, next.key, { state: 'submitted' })
  try {
    const r = await $.prompt.submit({ text: next.text, asUser: true })
    if (r?.drop) throw new Error(r.drop)
  } catch (err) {
    const why = String((err as Error)?.message ?? err)
    ask = null
    if (/stopped/i.test(why)) {
      // After the person stops Claude (Esc), Claude takes no prompt from a
      // mod until they type to it again. The comment waits for that.
      delete agent.asks[next.key]
      agent.agent.stopped = true
      await save($)
    } else await record($, next.key, { state: 'failed', answer: `Couldn't hand the comment to Claude: ${why}` })
  }
}

// One dim row above the prompt saying what Margin holds, so someone typing
// here knows the margin is live; redrawn when it changes.
let band = ''
function showStatus($: EngineInterface, text: string) {
  if (text === band) return
  band = text
  $.ui.invalidate('ui.render')
}

function statusLine(threads: { comments: unknown[] }) {
  const n = openCount(threads as any), name = doc!.split('/').pop()
  return `Margin · ${name}` + (n ? ` · ${n} open thread${n === 1 ? '' : 's'}` : '')
}

async function finish($: EngineInterface, state: string, answer: string) {
  if (!ask) return
  const done = ask
  ask = null
  const after = await read($, doc!)
  const edits = done.edits.length ? done.edits : [changed(done.before ?? null, after)].filter(Boolean)
  await record($, done.key, {
    state, answer, edits,
    ...(done.mixed ? { note: 'You also typed to Claude in the terminal during this turn.' } : {}),
  })
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const r = await next(e)
    doc = await $.env.get('MARGIN_DOC')
    if (!doc) return r
    agent = parseAgent(await read($, agentOf(doc)))
    // A turn this file says is under way belongs to a Claude that is gone,
    // unless this is a reload of the mod in the middle of that turn.
    const busy = (await $.session.info()).state?.status === 'busy'
    for (const [key, rec] of Object.entries(agent.asks) as [string, any][]) {
      if (rec.state !== 'submitted' && rec.state !== 'working') continue
      if (busy && rec.turnId) ask = { key, text: '', head: '', at: Date.now(), turnId: rec.turnId, before: null, edits: [] }
      else agent.asks[key] = { state: 'failed', answer: 'Claude stopped before it answered.', at: Date.now() }
    }
    const v = await $.session.version()
    agent.agent = {
      ...agent.agent, name: 'Claude Code', version: v.version, tested: TESTED, state: 'ready', stopped: false, at: Date.now(),
      warning: (v.base ?? v.version) === TESTED ? undefined
        : `Margin's Claude mod was tested with Claude Code ${TESTED}; this is ${v.version}. If comments stop getting answers, that's why.`,
    }
    await save($)
    await $.tool.register({
      name: 'comment',
      title: 'Margin comment',
      description: `Start a thread in the margin of ${doc}, on the first exact match of quote. Use it to raise a question, a concern or a suggestion about a passage for the person to see beside it.`,
      inputSchema: {
        type: 'object',
        properties: {
          quote: { type: 'string', description: 'An exact passage of the document, copied from it (a few words to a sentence).' },
          text: { type: 'string', description: 'Your note, addressed to the person. Light Markdown is fine.' },
        },
        required: ['quote', 'text'],
      },
      isDeferred: false,
    })
    // Margin writes the threads file; look at it often (a stat is cheap).
    $.clock.every(700, async () => {
      // A comment handed over that never started a turn while Claude sat idle
      // was lost somewhere; say so rather than wait forever.
      if (ask && !ask.turnId && Date.now() - ask.at > 15000 && (await $.session.info()).state?.status === 'idle') {
        await record($, ask.key, { state: 'failed', answer: "Claude didn't take the comment." })
        ask = null
      }
      const st = await $.fs.stat(threadsOf(doc!)).catch(() => null)
      const now = st ? `${st.size}:${st.mtimeMs}` : ''
      if (now === seen) return
      seen = now
      await pump($)
    })
    void pump($)
    return r
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    if (!band || e.props.hasSurvey) return next(e)
    const { Text } = $.ui.resolve(e)
    return h(Text, { dimColor: true }, band) as RenderElement
  })

  on('prompt.compose', async ($, e, next) => {
    const r = await next(e)
    if (!doc) return r
    return { ...r, sections: [...r.sections, { id: 'margin:brief', text: brief(doc), scope: 'session' as const }] }
  })

  on('turn.start', async ($, e, next) => {
    if (doc && ask && !ask.turnId && !e.agentId && e.text.includes(ask.head)) {
      ask.turnId = e.turnId
      ask.before = await read($, doc)
      await record($, ask.key, { state: 'working', turnId: e.turnId })
    }
    return next(e)
  })

  // Something the person types while a comment's turn runs joins that turn:
  // its answer may speak to both, so the thread says so.
  // The person typing to Claude also lifts a stop: waiting comments go on.
  on('prompt.submit', async ($, e, next) => {
    if (e.origin?.kind === 'plugin') return next(e)
    if (ask?.turnId && e.turnId === ask.turnId) ask.mixed = true
    if (agent.agent.stopped) { agent.agent.stopped = false; await save($); void pump($) }
    return next(e)
  })

  on('tool.call', async ($, e, next) => {
    if (!doc || !EDITS.has(e.tool) || (e as any).file_path !== doc || !ask?.turnId) return next(e)
    const ran = await next(e)
    if (ran.deny || ran.isError) return ran
    const input = e as any
    if (e.tool === 'Edit') ask.edits.push(input.new_string)
    ask.edits = ask.edits.filter(s => typeof s === 'string' && s.trim().length > 2).map(s => s.trim())
    return ran
  })

  // Claude's own threads: the tool writes them into the agent file and Margin
  // takes them into the margin. Answered here, so it asks no permission.
  on('tool.call', { tool: TOOL }, async ($, e) => {
    const { quote, text } = e as any
    const src = doc ? await read($, doc) : null
    if (!doc || src === null) return { deny: 'No Margin document is open.' }
    if (typeof quote !== 'string' || !quote.trim() || !src.includes(quote)) return { deny: 'That quote is not in the document; copy a passage exactly.' }
    if (typeof text !== 'string' || !text.trim()) return { deny: 'Say something in text.' }
    const n = 1 + Math.max(0, ...agent.threads.map((t: any) => parseInt(String(t.key).slice(1), 10) || 0))
    agent.threads.push({ key: `a${n}`, quote, text: text.trim(), at: Date.now() })
    await save($)
    return { result: `Started a thread in the margin on "${quote.slice(0, 60)}".` }
  })

  on('turn.complete', async ($, e, next) => {
    const r = await next(e)
    if (!doc || e.agentId) return r
    // Any finished turn means a transcript exists to --resume next time.
    agent.agent.resume = await $.session.id()
    if (ask?.turnId === e.turnId) {
      await finish($, outcome(e.reason), e.answer)
      prune(agent, parseThreads(await read($, threadsOf(doc))))
    }
    await save($)
    void pump($)
    return r
  })

  on('session.end', async ($, e, next) => {
    if (doc) {
      if (ask) await finish($, 'failed', 'Claude stopped before it answered.')
      // After /clear the conversation starts over: there is nothing to resume.
      agent.agent = { ...agent.agent, state: e.reason === 'clear' ? 'ready' : 'gone', ...(e.reason === 'clear' ? { resume: undefined } : {}) }
      await save($)
    }
    return next(e)
  })
}
