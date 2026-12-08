// The values the Margin mod keeps in $.state: they survive a reload of the
// mod's code, and a new Claude process starts without them.
export type Running = { turnId: string } | null

declare module 'claude-code' {
  interface PluginState {
    margin: {
      // The main-loop turn running now, or null when Claude is idle.
      running: Running
      // When Claude last went idle (ms since the epoch).
      idleSince: number
    }
  }
}
