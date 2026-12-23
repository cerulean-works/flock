/**
 * Model-call traces kept as datasets: `calls` holds one row per model call and `scores`, beside it,
 * one per verdict. A trace is the rows of one `trace_id`, which both are indexed by.
 */

import { parentOf } from './datasets.ts';
import type { Cell, DatasetInfo, FoundRows } from './types.ts';

export interface Message {
	role: string;
	content: string;
}

/** What the writer of a row kept to find it by: its run, seed, format, licence and so on. */
export type Provenance = Record<string, unknown>;

export interface Call {
	id: string;
	name: string;
	model: string;
	startedAt: string;
	input: Message[];
	output: Message[];
	inputTokens: number | null;
	outputTokens: number | null;
	finish: string;
	provenance: Provenance;
}

export interface Score {
	id: string;
	/** The call scored; null when the whole trace is. */
	callId: string | null;
	name: string;
	value: number | null;
	passed: boolean | null;
	label: string | null;
	details: Record<string, unknown>;
	at: string;
	provenance: Provenance;
}

export interface Trace {
	id: string;
	/** In time order. */
	calls: Call[];
	scores: Score[];
	/** There are more rows than were sent. */
	more: boolean;
	/** Every verdict there is was read: none is newer than the index, left out or cut short. */
	checked: boolean;
}

export type Reason = 'Held text' | 'Exam text' | 'Text of unknown licence' | 'Text not checked yet';

/** Whether a dataset holds traces' calls and can find one: the columns read here, and an index the
 * API looks rows up by. */
export const holdsTraces = (info: DatasetInfo) =>
	['trace_id', 'call_id', 'input', 'output', 'provenance'].every((name) =>
		info.schema.some((field) => field.name === name)
	) &&
	info.details.indices.some(
		(i) => ['BTree', 'Bitmap'].includes(i.type) && i.columns.join() === 'trace_id'
	);

/** The dataset of verdicts beside a dataset of calls. */
export const scoresPath = (calls: string) => [parentOf(calls), 'scores'].filter(Boolean).join('/');

/**
 * The trace a search names: an id as it is, or a run and a seed (`run / seed`), whose id is the
 * first 32 hex digits of the SHA-256 of the two with a unit separator between them, as Lyrebird
 * makes it.
 */
export async function traceIdOf(search: string): Promise<string> {
	const pair = /^([^\s/]+)(?:\s*\/\s*|\s+)(\S.*)$/.exec(search.trim());
	if (!pair) return search.trim();
	const bytes = new TextEncoder().encode(`${pair[1]}\x1f${pair[2]}`);
	const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes));
	return Array.from(digest.subarray(0, 16), (b) => b.toString(16).padStart(2, '0')).join('');
}

const plain = (cell: Cell | undefined) => (cell && 'v' in cell ? cell.v : null);
const text = (cell: Cell | undefined) => String(plain(cell) ?? '');
const number = (cell: Cell | undefined) => {
	const v = plain(cell);
	return v === null ? null : Number(v);
};

/** A JSON cell, or `otherwise` when it is empty or was cut short. */
function parsed<T>(cell: Cell | undefined, otherwise: T): T {
	try {
		return JSON.parse(text(cell)) ?? otherwise;
	} catch {
		return otherwise;
	}
}

const cut = (cell: Cell | undefined) => !!cell && 'len' in cell && cell.len !== undefined;

/** Messages, or the cell's text when it holds something else or was too long to send whole. */
function messages(cell: Cell | undefined): Message[] {
	const all = parsed<unknown>(cell, null);
	if (!Array.isArray(all))
		return text(cell) ? [{ role: '', content: text(cell) + (cut(cell) ? '…' : '') }] : [];
	return all.map((m) => ({
		role: String(m?.role ?? ''),
		content: String(m?.parts ?? m?.content ?? '')
	}));
}

const records = (found: FoundRows) =>
	found.rows.map((row) => Object.fromEntries(found.columns.map((c, j) => [c.name, row[j]])));

/** In time order, each id once: a row written twice counts by its newest. */
function inOrder<T extends { id: string }>(rows: T[], at: (row: T) => string): T[] {
	const sorted = rows.sort((a, b) => Date.parse(at(a)) - Date.parse(at(b)));
	const newest = new Map(sorted.map((row) => [row.id, row]));
	return sorted.filter((row) => newest.get(row.id) === row);
}

/** A trace from its rows; `whole` when they include the ones the index doesn't cover. */
export function traceOf(
	id: string,
	calls: FoundRows,
	scores: FoundRows | null,
	whole: boolean
): Trace {
	const verdicts = scores ? records(scores) : [];
	return {
		id,
		calls: inOrder(
			records(calls).map((r) => ({
				id: text(r.call_id),
				name: text(r.name),
				model: text(r.model),
				startedAt: text(r.started_at),
				input: messages(r.input),
				output: messages(r.output),
				inputTokens: number(r.input_tokens),
				outputTokens: number(r.output_tokens),
				finish: text(r.finish_reason),
				provenance: parsed<Provenance>(r.provenance, {})
			})),
			(call) => call.startedAt
		),
		scores: inOrder(
			verdicts.map((r) => ({
				id: text(r.score_id),
				callId: plain(r.call_id) === null ? null : text(r.call_id),
				name: text(r.name),
				value: number(r.value),
				passed: plain(r.passed) as boolean | null,
				label: plain(r.label) === null ? null : text(r.label),
				details: parsed<Record<string, unknown>>(r.details, {}),
				at: text(r.scored_at),
				provenance: parsed<Provenance>(r.provenance, {})
			})),
			(score) => score.at
		),
		more: calls.more || !!scores?.more,
		checked: whole && !!scores && !scores.more && !verdicts.some((r) => cut(r.details))
	};
}

/**
 * Why a trace's text waits for the reader to ask for it, or null when it is open: only a trace
 * whose every row says its licence is `open`, and in which no check found an exam item, shows at
 * once. So it waits while a check may still be unread.
 */
export function withheld(trace: Trace): Reason | null {
	if (trace.scores.some((s) => Array.isArray(s.details.exam_hits) && s.details.exam_hits.length))
		return 'Exam text';
	const licences = [...trace.calls, ...trace.scores].map((row) => row.provenance.licence);
	if (licences.some((l) => l !== undefined && l !== 'open')) return 'Held text';
	if (!licences.every((l) => l === 'open')) return 'Text of unknown licence';
	return trace.checked ? null : 'Text not checked yet';
}

/** `write-document` as `Write document`, `judge_added` as `Judge added`. */
export function words(name: string): string {
	const spaced = name.replaceAll(/[-_]/g, ' ');
	return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}

/**
 * What a verdict came to: `Passed`, `Refused: copy`. One that isn't yes or no gives its label, its
 * number, or the numbers and flags it read.
 */
export function outcome(score: Score): string {
	if (score.passed !== null) {
		const yes = score.name === 'admit' ? 'Admitted' : 'Passed';
		const no = score.name === 'admit' ? 'Refused' : 'Not passed';
		return score.passed ? yes : score.label ? `${no}: ${words(score.label).toLowerCase()}` : no;
	}
	if (score.label) return words(score.label);
	if (score.value !== null) return String(score.value);
	// Numbers and flags quote no text, so they show for a held trace too.
	const read = Object.entries(score.details).filter(
		([, v]) => typeof v === 'number' || typeof v === 'boolean'
	);
	return read.map(([name, v]) => `${words(name).toLowerCase()} ${v}`).join(', ') || 'Recorded';
}

/** The state colour of a verdict. Only admission refuses: a check that wasn't passed may stand
 * beside an admitted output, so it raises no alarm of its own. */
export const tone = (score: Score) => {
	if (score.passed) return 'finished';
	return score.passed === false && score.name === 'admit' ? 'failed' : 'idle';
};
