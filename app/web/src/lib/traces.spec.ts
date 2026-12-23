import { describe, expect, it } from 'vitest';
import {
	type Score,
	type Trace,
	outcome,
	scoresPath,
	traceIdOf,
	traceOf,
	withheld
} from './traces.ts';
import type { Cell, FoundRows } from './types.ts';

const score = (over: Partial<Score> = {}): Score => ({
	id: 's',
	callId: 'c',
	name: 'check',
	value: null,
	passed: null,
	label: null,
	details: {},
	at: '2026-12-21T06:02:00+00:00',
	provenance: { licence: 'open' },
	...over
});
const trace = (...scores: Score[]): Trace => ({
	id: 't',
	calls: [],
	scores,
	more: false,
	checked: true
});

describe('traceIdOf', () => {
	it('takes an id as it is, and hashes a run and a seed as Lyrebird does', async () => {
		const id = '0123456789abcdef0123456789abcdef';
		expect(await traceIdOf(` ${id} `)).toBe(id);
		// hashlib.sha256(b"demo-1\x1fseed/42").hexdigest()[:32]
		const hashed = 'b3641903155f92ffe4a90b88dcb4547e';
		expect(await traceIdOf('demo-1 / seed/42')).toBe(hashed);
		expect(await traceIdOf('session-12/turn-3')).toBe('session-12/turn-3');
	});
});

describe('withheld', () => {
	it('shows only a trace whose every row is open and holds no exam item', () => {
		expect(withheld(trace(score()))).toEqual([]);
		expect(withheld(trace(score(), score({ provenance: { licence: 'held' } })))).toEqual([
			'Held text'
		]);
		expect(withheld(trace(score(), score({ provenance: {} })))).toEqual([
			'Text of unknown licence'
		]);
		expect(withheld(trace(score({ details: { exam_hits: [] } })))).toEqual([]);
		const both = score({ details: { exam_hits: [4] }, provenance: { licence: 'held' } });
		expect(withheld(trace(both))).toEqual(['Exam text', 'Held text']);
		expect(withheld(trace(score({ details: { exam_hits: [4] } })))).toEqual(['Exam text']);
	});

	it('keeps text back while a check may be unread', () => {
		expect(withheld({ ...trace(score()), checked: false })).toEqual([
			'Text not checked for exam items'
		]);
	});
});

describe('traceOf', () => {
	it('puts calls in time order and keeps what there is of a message cut short', () => {
		const columns = ['call_id', 'started_at', 'input', 'input_tokens'].map((name) => ({
			name,
			type: 'string'
		}));
		const calls: FoundRows = {
			version: 1,
			columns,
			more: true,
			rows: [
				[
					{ k: 'str', v: 'late' },
					{ k: 'time', v: '2026-12-21T14:03:00+08:00' },
					{ k: 'json', v: '[{"role":"user","con', len: 900 },
					{ k: 'null' }
				],
				[
					{ k: 'str', v: 'early' },
					{ k: 'time', v: '2026-12-21T06:02:00+00:00' },
					{ k: 'json', v: '[{"role":"user","content":"hi","parts":null}]' },
					{ k: 'num', v: 12 }
				]
			]
		};
		const got = traceOf('t', calls, null, true);
		expect(got.calls.map((c) => c.id)).toEqual(['early', 'late']);
		expect(got.calls[0].input).toEqual([{ role: 'user', content: 'hi' }]);
		expect(got.calls[0].inputTokens).toBe(12);
		expect(got.calls[1].input[0].content).toBe('[{"role":"user","con…');
		expect(got.calls[1].inputTokens).toBeNull();
		expect(got.more).toBe(true);
		expect(got.checked).toBe(false); // no verdicts were read
	});

	it('takes a row written twice once, and an output that is no list of messages', () => {
		const names = ['call_id', 'started_at', 'output'];
		const row = (at: string, output: string): Cell[] => [
			{ k: 'str', v: 'doc' },
			{ k: 'time', v: at },
			{ k: 'str', v: output }
		];
		const calls: FoundRows = {
			version: 1,
			columns: names.map((name) => ({ name, type: 'string' })),
			more: false,
			rows: [row('2026-12-21T06:03:00Z', '42'), row('2026-12-21T06:02:00Z', 'older')]
		};
		const got = traceOf('t', calls, { ...calls, rows: [] }, true);
		expect(got.calls.map((c) => c.output)).toEqual([[{ role: '', content: '42' }]]);
	});

	it('counts no check made before the text it is on, nor asks one of the whole trace', () => {
		const at = (call: string, first: string | null) => {
			const cell = (v: string | null): Cell => (v === null ? { k: 'null' } : { k: 'str', v });
			const found = (rows: Record<string, string | null>[]): FoundRows => ({
				version: 1,
				columns: Object.keys(rows[0]).map((name) => ({ name, type: 'string' })),
				more: false,
				rows: rows.map((row) => Object.values(row).map(cell))
			});
			const scored_at = '2026-12-21T07:00:00Z';
			return traceOf(
				't',
				found([{ call_id: 'doc', started_at: call }]),
				found([
					{ score_id: 'screen', call_id: 'doc', scored_at, details: '{"exam_hits": []}' },
					{ score_id: 'rank', call_id: first, scored_at, details: '{"rank": 1}' }
				]),
				true
			).checked;
		};
		expect(at('2026-12-21T06:00:00Z', 'doc')).toBe(true);
		expect(at('2026-12-21T06:00:00Z', null)).toBe(true);
		expect(at('2026-12-21T08:00:00Z', 'doc')).toBe(false);
	});

	it('reads a message in parts', () => {
		const calls = (output: unknown): FoundRows => ({
			version: 1,
			columns: [{ name: 'output', type: 'string' }],
			more: false,
			rows: [[{ k: 'json', v: JSON.stringify([output]) }]]
		});
		const said = (output: unknown) =>
			traceOf('t', calls(output), null, true).calls[0].output[0].content;
		expect(said({ content: [{ type: 'text', text: 'hi' }] })).toBe('hi');
		expect(said({ content: 'the answer', parts: [] })).toBe('the answer');
		expect(said({ content: [{ type: 'image' }] })).toBe('[{"type":"image"}]');
	});

	it('is checked once every document was looked over for exam items', () => {
		const calls = (...docs: string[]): FoundRows => ({
			version: 1,
			columns: ['call_id', 'provenance'].map((name) => ({ name, type: 'string' })),
			more: false,
			rows: docs.map((doc) => [
				{ k: 'str', v: `call/${doc}` },
				{ k: 'str', v: JSON.stringify(doc ? { doc_id: doc } : {}) }
			])
		});
		const columns = ['score_id', 'call_id', 'details'].map((name) => ({ name, type: 'string' }));
		const checked = (verdicts: [string, string][], whole = true, more = false, of = calls('')) => {
			const rows = verdicts.map(([call, details], i): Cell[] => [
				{ k: 'str', v: `s${i}` },
				{ k: 'str', v: call },
				{ k: 'str', v: details }
			]);
			return traceOf('t', of, { version: 1, columns, rows, more }, whole).checked;
		};
		const hits = '{"exam_hits": []}';
		expect(checked([['a', hits]])).toBe(true);
		expect(checked([['a', '{}'], ['a', hits]])).toBe(true); // prettier-ignore
		expect(checked([['a', hits]], false)).toBe(false); // newer rows are unread
		expect(checked([['a', hits]], true, true)).toBe(false); // rows were left out
		expect(checked([])).toBe(false);
		expect(checked([['a', hits], ['b', '{}']])).toBe(false); // prettier-ignore
		expect(checked([['a', hits]], true, false, calls('', 'a'))).toBe(true);
		expect(checked([['a', hits]], true, false, calls('a', 'b'))).toBe(false); // b has no verdict
		expect(checked([['a', hits]], true, false, { ...calls('a'), more: true })).toBe(false);
		// Two calls for one document, each with a verdict: both must have been looked over.
		expect(checked([['call/a', hits], ['a', '{}']], true, false, calls('a'))).toBe(false); // prettier-ignore
		// The verdict names its call alone, which names the document.
		expect(checked([['call/a', hits]], true, false, calls('a'))).toBe(true);
		// One verdict that can't be read may have found an item.
		expect(checked([['a', hits], ['a', '{"rank": NaN, "exam_hits": [4]}']])).toBe(false); // prettier-ignore
	});
});

it('names the verdicts beside a dataset of calls', () => {
	expect(scoresPath('traces/backlog/calls')).toBe('traces/backlog/scores');
	expect(scoresPath('calls')).toBe('scores');
});

it('words a verdict by what it came to', () => {
	expect(outcome(score({ name: 'admit', passed: true }))).toBe('Admitted');
	expect(outcome(score({ name: 'admit', passed: false, label: 'near_duplicate' }))).toBe(
		'Refused: near duplicate'
	);
	expect(outcome(score({ name: 'judge', passed: false }))).toBe('Not passed');
	expect(outcome(score({ value: 0.5 }))).toBe('0.5');
	expect(outcome(score({ details: { rank_embed: 1, quoted: 'text', near: null } }))).toBe(
		'rank embed 1'
	);
	expect(outcome(score())).toBe('Recorded');
});
