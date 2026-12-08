import { describe, expect, it } from 'vitest';
import {
	accuracySuites,
	evalsHref,
	modelName,
	parseSide,
	sideText,
	stepText,
	trainingLabel,
	type BoardEntry,
	type SideScores
} from './leaderboard.ts';

const entry = (over: Partial<BoardEntry>): BoardEntry => ({
	name: 'x',
	project: 'p',
	run: 'r',
	created_at: 0,
	source: 'eval',
	state: 'finished',
	step: null,
	verified: true,
	settings: {},
	differs: [],
	values: {},
	cells: {},
	pinned_by: null,
	pinned_at: 0,
	declared: [],
	added: true,
	...over
});

describe('evalsHref', () => {
	it('names a board in the query, and none for the org’s own', () => {
		expect(evalsHref('lab')).toBe('/evals/lab');
		expect(evalsHref('lab', null)).toBe('/evals/lab');
		expect(evalsHref('lab', 'canary.zh')).toBe('/evals/lab?board=canary.zh');
	});
});

describe('sides', () => {
	it('reads a side back as written, with or without a step', () => {
		for (const side of [
			{ project: 'canary', run: 'zli7myil', step: null },
			{ project: 'canary', run: 'zli7myil', step: 48000 }
		])
			expect(parseSide(sideText(side))).toEqual(side);
	});

	it('refuses anything that is not project/run', () => {
		for (const text of [null, '', 'run', 'a/b/c', 'a/b@x', '/b'])
			expect(parseSide(text)).toBeNull();
	});
});

describe('modelName', () => {
	it('names a Hugging Face repo by its name, without the commit', () => {
		expect(modelName(entry({ name: 'Qwen/Qwen2.5-7B@f751b8828ef23efd' }))).toBe('Qwen2.5-7B');
	});

	it('names a Flock model by its path and version', () => {
		expect(modelName(entry({ name: 'flock:cerulean/canary-1b@1' }))).toBe('canary-1b@1');
		expect(modelName(entry({ name: 'flock:cerulean/folder/canary-1b' }))).toBe('canary-1b');
	});

	it('names a training run by itself', () => {
		expect(modelName(entry({ name: 'canary-11w4', source: 'training' }))).toBe('canary-11w4');
	});
});

describe('stepText', () => {
	it('shortens thousands', () => {
		expect([999, 1000, 1500, 48000, 11785].map(stepText)).toEqual([
			'999',
			'1k',
			'1.5k',
			'48k',
			'11.8k'
		]);
	});
});

describe('trainingLabel', () => {
	it('marks a live training row with its step, docs, dtype and whether it is verified', () => {
		const label = trainingLabel(
			entry({
				source: 'training',
				state: 'running',
				step: 48000,
				verified: false,
				settings: { limit: 500, dtype: 'torch.bfloat16' }
			})
		);
		expect(label?.text).toBe('@48k · in training');
		expect(label?.hint).toContain('500 docs per task · bf16 · unverified');
	});

	it('never says a run that has stopped is in training', () => {
		for (const state of ['finished', 'failed', 'crashed'] as const) {
			const label = trainingLabel(entry({ source: 'training', state, step: 236000 }));
			expect(label?.text).toBe('@236k · in-loop');
			expect(label?.hint).toContain('Scored during training at step 236000');
		}
		const preempting = entry({ source: 'training', state: 'preempting', step: 1500 });
		expect(trainingLabel(preempting)?.text).toBe('@1.5k · in training');
	});

	it('leaves an eval run unmarked', () => {
		expect(trainingLabel(entry({}))).toBeNull();
	});
});

describe('accuracySuites', () => {
	const side = (values: Record<string, number>, members: Record<string, string[]>): SideScores => ({
		source: 'eval',
		members,
		step: null,
		steps: [],
		values
	});

	it('takes a suite whose every task scores accuracy, through member suites', () => {
		const members = { bank: ['qa', 'lm'], qa: ['arc'], lm: ['wiki'], all_acc: ['arc'] };
		const a = side({ 'arc/acc_raw': 0.5, 'wiki/bpb': 1.1, 'arc/docs_per_second': 9 }, members);
		const b = side({ 'arc/acc_per_char': 0.4 }, {});
		expect(accuracySuites(a, b).sort()).toEqual(['all_acc', 'qa']);
	});
});
