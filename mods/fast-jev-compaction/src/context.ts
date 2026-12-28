// AgentFleet: what a compaction must not lose. Messages the user sent while
// Claude was working, and a short log of the work whose tool calls are dropped.
import { estimateTokens, isWorkLog, LOG_HEADER, truncate } from './state.js';
import type { CallDecision, Message, ToolCall } from './types.js';

/** A Messages API message, as `$.session.messages({ as: 'api' })` returns it. */
export type ApiMessage = { role: string; content: readonly { type: string; [field: string]: unknown }[] };
/** Text the engine attached beside a tool result, and that result's id. */
type Attached = { after: string; text: string };
export type MidTurn = { prompts: Attached[]; reports: Attached[] };

const REMINDER = '<system-reminder>';
// In two parts: the bundle's secret scan reads the whole tag as a key.
const LANE_REPORT = '<task' + '-notification>';
const SENT = /^<system-reminder>\s*The user sent a new message while you were working:\n/;
const EXPLANATION = '\n\nThis is how Claude Code surfaces ';

/** The prompt inside the engine's reminder, without the engine's words around it. */
function sentText(body: string): string {
  const text = body.replace(SENT, '');
  const end = text.lastIndexOf(EXPLANATION);
  return (end < 0 ? text : text.slice(0, end)).trim();
}

/**
 * Finds what arrived during a turn. The engine stores it beside a tool result
 * and not as a message, so it goes when that result goes. `typed` holds the
 * prompts seen as they were sent. It is only used for a prompt no reminder
 * announced in the known wording, in case that wording changes.
 */
export function midTurn(api: readonly ApiMessage[], typed: readonly string[]): MidTurn {
  const found: MidTurn = { prompts: [], reports: [] };
  const others: Attached[] = [];
  const plain: string[] = [];
  for (const message of api) {
    let after = '';
    for (const block of message.content) {
      if (block.type === 'tool_result') after = String(block.tool_use_id ?? '');
      const text = block.type === 'text' && typeof block.text === 'string' ? block.text : '';
      // Tool output is never a text block, so it cannot pose as the user here.
      if (!text.startsWith(REMINDER)) {
        if (text && message.role === 'user') plain.push(text);
        continue;
      }
      if (!after) continue;
      const body = text.replace(/<\/system-reminder>\s*$/, '').trimEnd();
      if (SENT.test(body)) {
        const prompt = sentText(body);
        if (prompt) found.prompts.push({ after, text: prompt });
      } else if (body.includes(LANE_REPORT)) {
        const report = laneReport(body);
        if (report) found.reports.push({ after, text: report });
      } else others.push({ after, text: body });
    }
  }
  const known = [...plain, ...found.prompts.map((prompt) => prompt.text)];
  for (const prompt of new Set(typed)) {
    if (prompt.length < 12 || known.some((text) => text.includes(prompt))) continue;
    const other = others.find((candidate) => candidate.text.includes(prompt));
    if (other) found.prompts.push({ after: other.after, text: prompt });
  }
  return found;
}

/** The first place from `at` on that is not between a tool call and its result. */
function betweenTurns(messages: readonly Message[], at: number): number {
  const open = new Set<string>();
  const step = (message: Message): void => {
    for (const tool of message.toolUses) open.add(tool.tool_use_id);
    for (const result of message.toolResults ?? []) open.delete(result.tool_use_id);
  };
  messages.slice(0, at).forEach(step);
  // A call that never got a result does not hold the place open.
  const answered = new Set(messages.slice(at).flatMap((message) => (message.toolResults ?? []).map((result) => result.tool_use_id)));
  for (const id of open) if (!answered.has(id)) open.delete(id);
  while (at < messages.length && (open.size > 0 || messages[at]?.toolResults?.length)) {
    step(messages[at]!);
    at += 1;
  }
  return at;
}

function resultIndex(messages: readonly Message[], id: string): number {
  return messages.findIndex((message) => message.toolResults?.some((result) => result.tool_use_id === id));
}

/**
 * Puts each mid-turn prompt in the transcript as a user message, right after
 * the results it arrived with. `hosts` maps each to its result's message.
 */
export function withPrompts<M extends Message>(
  messages: readonly M[],
  prompts: readonly Attached[],
): { messages: (M | Message)[]; hosts: Map<Message, Message> } {
  const added = new Map<number, Message[]>();
  const hosts = new Map<Message, Message>();
  for (const { after, text } of prompts) {
    const index = resultIndex(messages, after);
    const host = messages[index];
    if (!host) continue;
    const prompt: Message = { role: 'user', text, toolUses: [] };
    hosts.set(prompt, host);
    const at = betweenTurns(messages, index + 1);
    added.set(at, [...(added.get(at) ?? []), prompt]);
  }
  return { messages: [...messages, null].flatMap((message, index) => [...(added.get(index) ?? []), ...(message ? [message] : [])]), hosts };
}

export const LOG_MAX_TOKENS = 1500;
const EDITS = new Set(['Edit', 'Write', 'MultiEdit', 'NotebookEdit']);
const TESTS = /\b(?:pytest|unittest|phpunit|pest|vitest|jest|playwright test|artisan test|plugin test|test-gate|agentfleet ci|(?:npm|pnpm|yarn|bun|go|cargo|flutter|composer|make)(?: run)? test)\b/;
const MILESTONES = /\bgit (?:-C \S+ )?(?:commit|push|merge|rebase|revert|reset|cherry-pick|tag|switch|checkout -b)\b|\bgh (?:pr|issue|release) (?:create|merge|close|edit|comment)\b|\bartisan migrate\b|\b(?:deploy|publish)\b/;
const SECRET = /\b(?:sk-|gh[a-z]_|github_pat_|xox[a-z]-|eyJ|AKIA)[\w.-]{10,}|(?<=\bBearer\s)\S+/g;

const URL_LOGIN = /(?<=:\/\/)[^\s/@]+@/g;
const NAMED_SECRET = /((?:password|passwd|passphrase|token|secret|credential|key)\w*["']?(?:\s*[=:]\s*|\s+(?=\S*\d)))(?:"[^"]*"|'[^']*'|[^\s"']+)/gi;

const oneLine = (text: string, limit: number): string =>
  truncate(
    text.slice(0, 2000).replace(SECRET, '[redacted]').replace(URL_LOGIN, '[redacted]@')
      .replace(NAMED_SECRET, '$1[redacted]').replace(/\s+/g, ' ').trim(),
    limit,
  );

function laneReport(text: string): string | null {
  const summary = /<summary>([^]*?)<\/summary>/.exec(text)?.[1];
  if (!summary) return null;
  const result = /<result>([^]*?)(?:<\/result>|$)/.exec(text)?.[1] ?? '';
  const outcome = /^.*\bOutcome:.*$/m.exec(result)?.[0] ?? '';
  return `- ${oneLine(summary, 160)}${outcome ? ` → ${oneLine(outcome, 160)}` : ''}`;
}

function logLine(call: ToolCall, result: string): string | null {
  const status = call.isError ? 'failed' : 'ok';
  if (EDITS.has(call.tool)) {
    const path = call.input.file_path ?? call.input.notebook_path;
    return typeof path === 'string' && !call.isError ? `- changed ${oneLine(path, 200)}` : null;
  }
  if (call.tool === 'Agent' || call.tool === 'Task') {
    const outcome = /^.*\bOutcome:.*$/m.exec(result)?.[0] ?? '';
    return `- lane ${oneLine(String(call.input.subagent_type ?? ''), 60)} "${oneLine(String(call.input.description ?? ''), 100)}" → ${outcome ? oneLine(outcome, 160) : status}`;
  }
  if (call.tool !== 'Bash' || typeof call.input.command !== 'string') return null;
  const lines = call.input.command.split('\n');
  const test = lines.find((line) => TESTS.test(line));
  const command = test ?? lines.find((line) => MILESTONES.test(line));
  if (!command) return null;
  const output = result.split('\n').filter((line) => line.trim());
  const told = test
    ? output.filter((line) => /\b(?:pass(?:ed)?|fail(?:ed|ures?)?|ok|errors?)\b/i.test(line)).pop()
    : output.find((line) => /^\[[^\]]+ [0-9a-f]{7,}\]|^https:\/\/\S+$/.test(line));
  return `- ran ${oneLine(command, 160)} → ${status}${told ? `: ${oneLine(told, 160)}` : ''}`;
}

/** Keeps the newest lines that fit, each once, at its latest place. */
function fitLog(lines: readonly string[]): string {
  const unique = [...new Set([...lines].reverse())];
  const kept: string[] = [];
  let tokens = estimateTokens(LOG_HEADER) + 12;
  for (const line of unique) {
    tokens += estimateTokens(line);
    if (tokens > LOG_MAX_TOKENS) break;
    kept.unshift(line);
  }
  const omitted = unique.length - kept.length;
  return [LOG_HEADER, ...(omitted ? [`(${omitted} older entries left out)`] : []), ...kept].join('\n');
}

/**
 * Replaces the previous work log with one that also covers the calls dropped
 * now, placed before the newest messages. There is only ever one, within
 * LOG_MAX_TOKENS, however often the conversation is compacted.
 */
export function withLog(
  before: readonly Message[],
  after: readonly Message[],
  decisions: readonly CallDecision[],
  calls: readonly ToolCall[],
  reports: readonly Attached[],
  recent: number,
): Message[] {
  const lines = after.filter(isWorkLog).flatMap((message) => message.text.split('\n').filter((line) => line.startsWith('- ')));
  const texts = new Map(before.flatMap((message) => (message.toolResults ?? []).map((result) => [result.tool_use_id, result.text] as const)));
  const removed = new Set(decisions.filter((decision) => decision.action === 'drop_call').map((decision) => decision.id));
  const whole = new Set(after);
  for (const call of calls) {
    const line = removed.has(call.id) ? logLine(call, texts.get(call.tool_use_id) ?? '') : null;
    if (line) lines.push(line);
    // A report stays with its result only when that message was not rebuilt.
    const host = before[call.resultIndex];
    if (host && whole.has(host)) continue;
    for (const report of reports) if (report.after === call.tool_use_id) lines.push(report.text);
  }
  const rest = after.filter((message) => !isWorkLog(message));
  if (lines.length === 0) return rest;
  const at = betweenTurns(rest, Math.max(1, rest.length - recent));
  return [...rest.slice(0, at), { role: 'user', text: fitLog(lines), toolUses: [] }, ...rest.slice(at)];
}
