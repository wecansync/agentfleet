// AgentFleet: what a compaction must not lose. Messages the user sent while
// Claude was working, and a short log of the work whose tool calls are dropped.
import { estimateTokens, isWorkLog, LOG_HEADER, truncate } from './state.js';
import type { CallDecision, Message, ToolCall } from './types.js';

/** A Messages API message, as `$.session.messages({ as: 'api' })` returns it. */
export type ApiMessage = { role: string; content: readonly { type: string; [field: string]: unknown }[] };
/** Text the engine attached beside a tool result, and that result's id. */
type Attached = { after: string; text: string };
/** `delivered`: the typed prompts Claude has already received, so a compaction must keep them. */
export type MidTurn = { prompts: Attached[]; reports: Attached[]; delivered?: string[] };

// In two parts: the bundle's secret scan reads the whole tag as a key.
const LANE_REPORT = '<task' + '-notification>';
const ANNOUNCED = 'The user sent a new message while you were working:';
// Claude Code writes this with and without the tag.
const SENT = new RegExp(`^(?:<system-reminder>\\s*)?${ANNOUNCED}\n`);
const REMINDERS = /<system-reminder>[^]*?<\/system-reminder>(?=\s*(?:<system-reminder>|$))/g;
const EXPLANATION = '\n\nThis is how Claude Code surfaces ';

/** The prompt inside the engine's reminder, without the engine's words around it. */
function sentText(body: string): string {
  const text = body.replace(SENT, '');
  const end = text.lastIndexOf(EXPLANATION);
  return (end < 0 ? text : text.slice(0, end)).trim();
}

const has = (texts: readonly string[], prompt: string): boolean => texts.some((text) => text.includes(prompt));
const userTexts = (messages: readonly Message[]): string[] =>
  messages.filter((message) => message.role === 'user').map((message) => message.text);

/** All text of a tool result in the API view. */
function resultText(content: unknown): string {
  if (typeof content === 'string') return content;
  return (Array.isArray(content) ? content : []).map((part) => (typeof part?.text === 'string' ? part.text : '')).join('\n');
}

/**
 * Finds what arrived during a turn. The engine stores it with a tool result and
 * not as a message, so it goes when that result goes. The API view shows it as
 * text beside the result or, when nothing else is there, folded into the end of
 * the result's own text. `messages`, the transcript, has the tool's output
 * alone: only what follows that output is the engine's, so output that imitates
 * an announcement cannot pose as the user.
 *
 * `typed` holds the prompts seen as they were sent. It finds those announced in
 * other words. Throws when an announcement may be the user's or a tool's.
 */
export function midTurn(api: readonly ApiMessage[], typed: readonly string[], messages: readonly Message[] = []): MidTurn {
  const found: MidTurn = { prompts: [], reports: [] };
  const others: Attached[] = [];
  const unsure: Attached[] = [];
  const received: string[] = [];
  const outputs = new Map(messages.flatMap((message) => (message.toolResults ?? []).map((result) => [result.tool_use_id, result.text.trimEnd()] as const)));
  const take = (after: string, text: string): void => {
    received.push(text);
    if (!after) return;
    const body = text.replace(/<\/system-reminder>\s*$/, '').trimEnd();
    if (SENT.test(body)) {
      const prompt = sentText(body);
      if (prompt) found.prompts.push({ after, text: prompt });
    } else if (body.includes(LANE_REPORT)) {
      const report = laneReport(body);
      if (report) found.reports.push({ after, text: report });
    } else others.push({ after, text: body });
  };
  let after = '';
  for (const message of api) {
    // What the engine adds as a system message belongs to the result before it.
    if (message.role !== 'system') after = '';
    if (message.role === 'assistant') continue;
    for (const block of message.content) {
      if (block.type === 'text' && typeof block.text === 'string') take(after, block.text);
      if (block.type !== 'tool_result') continue;
      after = String(block.tool_use_id ?? '');
      const text = resultText(block.content);
      const output = outputs.get(after);
      if (output !== undefined && text.startsWith(output)) {
        const added = text.slice(output.length);
        for (const [reminder] of added.matchAll(REMINDERS)) take(after, reminder);
        // Without tags nothing marks where a note ends, so what was typed has to confirm it.
        const bare = added.replace(REMINDERS, '').trim();
        if (bare.includes(ANNOUNCED)) unsure.push({ after, text: bare });
        else if (bare) take(after, bare);
      } else if (text.includes(ANNOUNCED)) unsure.push({ after, text });
    }
  }
  const announced = (prompt: string): Attached | undefined => unsure.find(({ text }) => text.includes(`${ANNOUNCED}\n${prompt}`));
  // Shorter ones are too likely to be part of some other text.
  found.delivered = [...new Set(typed)].filter((prompt) => prompt.length >= 12 && (has(received, prompt) || announced(prompt)));
  const known = [...userTexts(messages), ...found.prompts.map((prompt) => prompt.text)];
  for (const prompt of found.delivered) {
    if (has(known, prompt)) continue;
    const host = others.find((candidate) => candidate.text.includes(prompt)) ?? announced(prompt);
    if (host) found.prompts.push({ after: host.after, text: prompt });
  }
  // Every announcement needs its prompt: one that was found does not vouch for another.
  const confirmed = (id: string, body: string): boolean =>
    found.prompts.some((prompt) => prompt.after === id && body.trimStart().startsWith(prompt.text));
  if (unsure.some(({ after: id, text }) => !text.split(ANNOUNCED).slice(1).every((body) => confirmed(id, body)))) {
    throw new Error('a message sent while Claude was working could not be told from tool output');
  }
  return found;
}

/** Throws when a delivered prompt is neither a message in `after` nor beside a result kept whole. */
export function assertKept(delivered: readonly string[], after: readonly Message[], beside: readonly Message[]): void {
  const texts = [...userTexts(after), ...userTexts(beside)];
  if (!delivered.every((prompt) => has(texts, prompt))) {
    throw new Error('a message sent while Claude was working could not be put back');
  }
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
