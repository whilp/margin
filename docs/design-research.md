# Margin: how Claude's answers get into the margin (research, 2026-12-08)

> Historical notes from before the headless driver landed. Branch names,
> paths and the outbox they mention (`events.jsonl`) are gone; PROTOCOL.md
> and README.md describe Margin as it is.

Baseline: ~/work/herdr-margin (branch master, commit 7d95757). Margin types comments into
Claude's interactive TUI with `hc send`, then parses Claude Code's JSONL transcript
(`margin.py answers`) for the turn's final text and Edit new_strings. Brittle: undocumented
transcript format, prompt matching, turn-end heuristics, 1 MiB mod read limit.

All facts below were checked on Claude Code 2.1.335 on mack unless marked.

## Claude Code mod (branch claude-mod, ~/work/herdr-margin-mod)
Probe mod: mods/margin-probe/ (hooks/register.ts, passes `claude plugin validate`), logs
mods/probe.log, mods/sock-events.log. Authoring guide: the `plugin-authoring` skill.
- Load per launch: `claude --plugin-dir <dir>`; nothing global. Interactive load prompt: UNTESTED.
- Events: session.start {cwd, surface, isInteractive}; prompt.submit {text, origin:{kind: sdk|plugin|...}};
  turn.start {text, turnId}; turn.complete {answer, turnId, reason: answer|aborted|refusal|error,
  isAborted, usage}; tool.call hook gets full input (Edit file_path/old_string/new_string), and after
  `await next(e)` the result + isError; session.end {reason, sessionId, resume:{id}}.
- `$.prompt.submit({text, wait:true, asUser:true})` injects a user turn (queues until idle);
  without asUser the model sees "The <plugin> plugin sent a message: ...". wait:false = mid-turn.
- `$.http.fetch(url, {socketPath})` reaches a local unix-socket server (mod can't listen; long-poll,
  timeout up to 10 min). `$.fs`, `$.env`, `$.clock`, `$.process.spawn/run`, `$.state` (lasts:"transcript"
  survives resume), `$.session.append`, UI: panes/band/status line/toasts/slash commands.
- API is early access and moves between releases: pin/test the Claude version.

## Headless driver (branch headless, ~/work/herdr-margin-headless)
Scratch: sj/drv.py (working permission handshake), headless2/osc.sh, headless2/t1.py.
- One long-lived `claude -p --input-format stream-json --output-format stream-json --verbose
  --permission-prompt-tool stdio --resume S` (or --session-id S) handles many turns in one process.
  Slash commands sent as user text work in -p: /model, /compact (system/status compacting,
  compact_boundary), /effort, /fast, /rename, /config k=v, /mcp, skills/custom commands. TUI-only ones
  (/login, /resume picker, /rewind, diff/plan UI) do not.
- Events: system/init (session_id), assistant (text, tool_use with input), user (tool_result,
  is_error), system/permission_denied, system/post_turn_summary, result {result, stop_reason,
  session_id, total_cost_usd}.
- Permissions: CLI emits {"type":"control_request","request":{"subtype":"can_use_tool",tool_name,input,...}};
  reply control_response with behavior allow (+updatedInput) or deny + message. AskUserQuestion via same path.
  Without a permission host, -p edits are denied (Manual mode since 2.1.302). User settings allow-rules,
  hooks and mode still apply (don't pass --bare).
- NEVER run two processes on one session: concurrent --resume S silently branches; one branch is lost.
  Hand-off to the real TUI works if the driver stops the headless child first, runs
  `claude --resume S` in the foreground on the same tty, and restarts headless when it exits.
- `claude --bg`/attach cannot work (copies a running session; supervisor socket internal).
- Herdr status from the driver: OSC 7501.
  set:   ESC ] 7501 ; state=<idle|working|blocked|done|error>:app=claude-code[:id=N][:kind=permission|question|auth][:progress=0-100][:title=<b64>][:msg=<b64>] ESC \
  clear: ESC ] 7501 ; state=clear ESC \
  query: ESC]7501;?  -> reply ?:states=...:kinds=permission,question,auth
  Verified: a script under `hc run` printing these shows in `hc get`. `hc interrupt` sends Esc to
  status-reporting programs: map Esc to interrupt.
- Mod API: exec can't stream, 600 s max; so the driver lives in the pane (started like Claude is today,
  via pane.split argv) and talks to the mod through files watchFolder sees (inbox/*.json in,
  events.jsonl + state.json out), not hc send.
- Latency: resumed one-shot ~4 s; long-lived process avoids per-comment startup.

## Hooks (not chosen, but facts are useful to both)
Interactive tests (hooks2/events.log): no approval prompt for --settings hooks. New folder shows the
trust dialog whose DEFAULT is "No, exit" (send down, enter; Herdr shows blocked meanwhile). A message
queued mid-turn shares the running turn (one Stop, answers joined). Escape mid-turn fires no Stop
(status working -> idle). Long hc send pastes arrive wrapped in <pasted_content id=...>...</pasted_content>.
After a turn the input may show a grey suggestion: a bare Enter could accept it.
