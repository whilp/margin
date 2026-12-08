// Types for channel.js, which stays plain JavaScript so Margin's tests can load it.
export type AskRecord = { state: string; answer?: string; edits?: string[]; note?: string; turnId?: string; at: number }
export type Agent = { version: 1; agent: Record<string, any>; asks: Record<string, AskRecord>; threads: { key: string; quote: string; text: string; at: number }[] }
export type Threads = { comments: { id: string; status?: string; ask?: { key: string; text: string; at?: number } }[] }
export function threadsOf(doc: string): string
export function agentOf(doc: string): string
export function parseThreads(raw: string | null): Threads
export function parseAgent(raw: string | null): Agent
export function waiting(threads: Threads, agent: Agent): { key: string; text: string; at?: number }[]
export function headOf(text: string): string
export function outcome(reason: string): string
export function changed(before: string | null, after: string | null): string | null
export function prune(agent: Agent, threads: Threads): Agent
export function openCount(threads: Threads): number
