/**
 * Model-call traces kept as datasets: `calls` holds one row per model call and `scores`, beside it,
 * one per verdict. A trace is the rows of one `trace_id`, which both are indexed by.
 */

import { parentOf } from './datasets.ts';
import { t } from './i18n/index.ts';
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
	/** What the check read; null when that can't be read back. */
	details: Record<string, unknown> | null;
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
	/** Every row was read, and every document was looked over for exam items. */
	checked: boolean;
}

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

/** The run and the seed in `run / seed`, or null for anything else. */
export const pairOf = (search: string) =>
	/^(\S+)\s+\/\s+(\S.*)$/.exec(search.trim())?.slice(1) ?? null;

/**
 * The trace a search names: an id as it is, or a run and a seed (`run / seed`, spaces and all, as
 * an id may hold a slash), whose id is the
 * first 32 hex digits of the SHA-256 of the two with a unit separator between them, as Lyrebird
 * makes it.
 */
export async function traceIdOf(search: string): Promise<string> {
	const pair = pairOf(search);
	if (!pair) return search.trim();
	const bytes = new TextEncoder().encode(pair.join('\x1f'));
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

/** A message's content as text: as it is, or the texts of its parts, or their JSON. */
function said(content: unknown): string {
	if (typeof content === 'string') return content;
	if (!content || (Array.isArray(content) && !content.length)) return '';
	const texts = Array.isArray(content) ? content.map((part) => part?.text) : [];
	return texts.length && texts.every((t) => typeof t === 'string')
		? texts.join('\n\n')
		: JSON.stringify(content);
}

/** A JSON object's fields, none for an empty cell, or null when they can't be read. */
function fields(cell: Cell | undefined): Record<string, unknown> | null {
	if (!text(cell)) return {};
	const v = parsed<unknown>(cell, null);
	return v && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, unknown>) : null;
}

const cut = (cell: Cell | undefined) => !!cell && 'len' in cell && cell.len !== undefined;

/** Messages, or the cell's text when it holds something else or was too long to send whole. */
function messages(cell: Cell | undefined): Message[] {
	const all = parsed<unknown>(cell, null);
	if (!Array.isArray(all))
		return text(cell) ? [{ role: '', content: text(cell) + (cut(cell) ? '…' : '') }] : [];
	return all.map((m) => ({
		role: String(m?.role ?? ''),
		content: said(m?.parts) || said(m?.content)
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

/**
 * Whether every document of the trace, and every call a verdict is on, has a verdict that says
 * which exam items it matched, made since the call. A document is its rows' `doc_id`, as one may be
 * written over several calls; a call that names none, such as one that labels the seed, is no
 * document. A verdict that can't be read may have found an item.
 */
function examined(calls: Call[], scores: Score[]): boolean {
	const byId = new Map(calls.map((call) => [call.id, call]));
	const onCalls = scores.filter((s) => s.callId !== null);
	const documentOf = (s: Score) =>
		s.provenance.doc_id ?? byId.get(s.callId!)?.provenance.doc_id ?? s.callId;
	const exams = onCalls.filter((s) => {
		const call = byId.get(s.callId!);
		const older = call && Date.parse(s.at) < Date.parse(call.startedAt);
		return Array.isArray(s.details?.exam_hits) && !older;
	});
	const examinedCalls = new Set(exams.map((s) => s.callId));
	const examinedDocuments = new Set(exams.map(documentOf));
	return (
		exams.length > 0 &&
		scores.every((s) => s.details) &&
		onCalls.every((s) => examinedCalls.has(s.callId)) &&
		calls.every((c) => !c.provenance.doc_id || examinedDocuments.has(c.provenance.doc_id))
	);
}

/** A trace from its rows; `whole` when they include the ones the index doesn't cover. */
export function traceOf(
	id: string,
	calls: FoundRows,
	scores: FoundRows | null,
	whole: boolean
): Trace {
	const read = inOrder(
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
	);
	const verdicts = inOrder(
		(scores ? records(scores) : []).map((r) => ({
			id: text(r.score_id),
			callId: plain(r.call_id) === null ? null : text(r.call_id),
			name: text(r.name),
			value: number(r.value),
			passed: plain(r.passed) as boolean | null,
			label: plain(r.label) === null ? null : text(r.label),
			details: fields(r.details),
			at: text(r.scored_at),
			provenance: parsed<Provenance>(r.provenance, {})
		})),
		(score) => score.at
	);
	const more = calls.more || !!scores?.more;
	return {
		id,
		calls: read,
		scores: verdicts,
		more,
		checked: whole && !!scores && !more && examined(read, verdicts)
	};
}

/**
 * Why a trace's text waits for the reader to ask for it; nothing when it is open. Only a trace
 * whose every row says its licence is `open`, and whose every document was looked over for exam
 * items and holds none, shows at once.
 */
export function withheld(trace: Trace): string[] {
	const reasons: string[] = [];
	const hits = trace.scores.map((s) => s.details?.exam_hits);
	if (hits.some((h) => Array.isArray(h) && h.length)) reasons.push(t('traces.exam'));
	const licences = [...trace.calls, ...trace.scores].map((row) => row.provenance.licence);
	if (licences.some((l) => l !== undefined && l !== 'open')) reasons.push(t('traces.held'));
	if (licences.some((l) => l === undefined)) reasons.push(t('traces.unknownLicence'));
	if (!trace.checked) reasons.push(t('traces.unchecked'));
	return reasons;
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
		const admission = score.name === 'admit';
		if (score.passed) return admission ? t('traces.admitted') : t('traces.passed');
		if (!score.label) return admission ? t('traces.refused') : t('traces.notPassed');
		const reason = words(score.label).toLowerCase();
		return admission ? t('traces.refusedFor', { reason }) : t('traces.notPassedFor', { reason });
	}
	if (score.label) return words(score.label);
	if (score.value !== null) return String(score.value);
	// Numbers and flags quote no text, so they show for a held trace too.
	const read = Object.entries(score.details ?? {}).filter(
		([, v]) => typeof v === 'number' || typeof v === 'boolean'
	);
	return (
		read.map(([name, v]) => `${words(name).toLowerCase()} ${v}`).join(', ') || t('traces.recorded')
	);
}

/** The state colour of a verdict. Only admission refuses, in red: a check that wasn't passed may
 * stand beside an admitted output, so it is a warning. */
export const tone = (score: Score) => {
	if (score.passed) return 'finished';
	if (score.passed === null) return 'idle';
	return score.name === 'admit' ? 'failed' : 'preempting';
};
