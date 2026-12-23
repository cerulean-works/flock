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
		expect(await traceIdOf('demo-1 seed/42')).toBe(hashed);
	});
});

describe('withheld', () => {
	it('shows only a trace whose every row is open and holds no exam item', () => {
		expect(withheld(trace(score()))).toBeNull();
		expect(withheld(trace(score(), score({ provenance: { licence: 'held' } })))).toBe('Held text');
		expect(withheld(trace(score(), score({ provenance: {} })))).toBe('Text of unknown licence');
		expect(withheld(trace(score({ details: { exam_hits: [] } })))).toBeNull();
		expect(withheld(trace(score({ details: { exam_hits: [4] } })))).toBe('Exam text');
	});

	it('keeps text back while a check may be unread', () => {
		expect(withheld({ ...trace(score()), checked: false })).toBe('Text not checked yet');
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
		expect(got.checked).toBe(true);
		expect(traceOf('t', calls, { ...calls, rows: [] }, false).checked).toBe(false);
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
