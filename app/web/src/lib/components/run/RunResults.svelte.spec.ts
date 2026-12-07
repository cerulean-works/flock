import { afterEach, describe, expect, it, vi } from 'vitest';
import { page as screen } from 'vitest/browser';
import { render } from 'vitest-browser-svelte';
import '../../../routes/layout.css';
import ComparePage from '../../../routes/(app)/evals/[org]/compare/+page.svelte';
import { page, resetApp } from '#lib/testing/app.svelte.ts';
import { itemTasks } from '#lib/evals.ts';
import type { EvalResults, ItemDiff, RunDetail } from '#lib/types.ts';
import RunResults from './RunResults.svelte';

vi.mock('$app/navigation', () => import('#lib/testing/app.svelte.ts'));
vi.mock('$app/state', () => import('#lib/testing/app.svelte.ts'));
// The compare page's charts reach the run dialogs' forms.
vi.mock('$app/forms', () => import('#lib/testing/app.svelte.ts'));

const run = (id: string, display_name: string | null = null) =>
	({ id, entity: 'acme', project: 'evals', display_name }) as RunDetail;

/** The compare page's pair, as its load names it (`/evals/acme/compare?a=evals/r1&b=evals/r2`). */
const PAIR = {
	org: 'acme',
	sideA: { project: 'evals', run: 'r1', step: null },
	sideB: { project: 'evals', run: 'r2', step: null },
	scores: null
};

const RESULTS = {
	schema_version: 9,
	provenance: {
		model: 'allenai/OLMo-2-0425-1B@a1847dff',
		model_digest: null,
		flock_commit: '1fa70ea',
		command: 'flock eval run --suite base_easy',
		device: 'NVIDIA H200',
		dtype: 'bfloat16',
		batch_tokens: 16384,
		max_length: 4096,
		add_bos: false,
		attention: 'sdpa',
		sdpa_backend: 'EFFICIENT_ATTENTION',
		torch: '2.14.1',
		transformers: '5.20.1',
		tokenizers: '0.23.3',
		datasets: '5.1.0',
		python: '3.14.7',
		created_at: '2026-11-21T04:25:07+00:00'
	},
	suites: [
		{ suite: 'arc', suite_hash: 'a'.repeat(64), members: ['arc_easy'], metric: null, score: 0.5 }
	],
	tasks: [
		{
			task: 'tw_exam',
			task_hash: 'e'.repeat(64),
			dataset: {
				repo: 'cerulean-works/tw-mock-exams',
				revision: 'e62f9adf',
				subset: 'chemistry',
				split: 'test',
				private: true
			},
			primary_metric: 'acc_per_char',
			metrics: { acc_per_char: 0.17863397300243378, bpb: 2.4 },
			num_docs: 571,
			limit: null,
			truncation: { requests: 0, docs: 0, max_tokens_cut: 0 }
		}
	]
} as EvalResults;

// The items ask Flock through the dashboard; these tests answer that no run has text.
function noText() {
	const message = 'run:acme/evals/r1 is schema 10, whose predictions hold no text';
	vi.stubGlobal(
		'fetch',
		vi.fn(async () => new Response(JSON.stringify({ message }), { status: 409 }))
	);
}

afterEach(() => {
	vi.unstubAllGlobals();
});

describe('the Results tab', () => {
	it('shows suites, each task’s primary metric, its hash to copy and dataset, and the provenance', async () => {
		noText();
		// The metric and docs columns show from the small breakpoint up.
		await screen.viewport(1280, 800);
		render(RunResults, { run: run('r1'), results: RESULTS });
		const task = screen.getByRole('row').filter({ hasText: 'tw_exam' });
		await expect.element(task).toBeVisible();
		await expect.element(task.getByText('acc_per_char')).toBeVisible();
		await expect.element(task.getByText('571')).toBeVisible();
		// The hash isn't a column: a copy away on the name's row.
		await expect.element(task.getByRole('button', { name: 'Copy the hash' })).toBeInTheDocument();
		await expect.element(task.getByLabelText('Private dataset')).toBeInTheDocument();
		await expect.element(screen.getByText('EFFICIENT_ATTENTION')).toBeVisible();
		await expect
			.element(screen.getByRole('row').filter({ hasText: 'arc' }).getByText('50.0%'))
			.toBeVisible();
	});

	it('offers its items, wrong ones by default, counted from the accuracy and the docs', async () => {
		noText();
		render(RunResults, { run: run('r1'), results: { ...RESULTS, schema_version: 11 } });
		// 0.1786 of 571 docs right is 102.
		await expect.element(screen.getByRole('radio', { name: /Wrong/ })).toHaveTextContent('469');
		await expect.element(screen.getByRole('radio', { name: /Right/ })).toHaveTextContent('102');
		await expect.element(screen.getByRole('radio', { name: /All/ })).toHaveTextContent('571');
		await expect.element(screen.getByRole('alert')).toHaveTextContent(/schema 10/);
	});

	it('says how to read the items of a run scored before predictions held text', async () => {
		render(RunResults, { run: run('r1'), results: RESULTS });
		await expect.element(screen.getByText(/hold no text \(results schema 9\)/)).toBeVisible();
		expect(screen.getByRole('radio').all()).toHaveLength(0);
	});

	it('says which schemas it reads instead of guessing at another', async () => {
		noText();
		render(RunResults, { run: run('r1'), results: { ...RESULTS, schema_version: 13 } });
		await expect.element(screen.getByText(/has schema 13/)).toBeVisible();
		await expect
			.element(screen.getByText(/The dashboard reads schemas 8, 9, 10, 11, 12\./))
			.toBeVisible();
	});
});

const DIFF: ItemDiff = {
	a: 'allenai/OLMo-2-0425-1B@a1847dff',
	b: 'meta-llama/Llama-3.2-1B@4e20de36',
	tasks: [
		{
			task: 'arc_easy',
			task_hash: 'h'.repeat(64),
			metric: 'acc_per_char',
			num_docs: 5,
			both_right: 1,
			both_wrong: 1,
			only_a: ['Mercury_1', 'Mercury_2'],
			only_b: ['Mercury_3']
		}
	],
	not_compared: [
		['paloma', 'not_accuracy'],
		['mine', 'only_a']
	],
	schema_version: 1
};

const answer = { diff: DIFF, refusal: null };

describe('the compare page', () => {
	it('shows the four counts per task, and the ids of a cell when the runs have no text', async () => {
		noText();
		resetApp('http://flock.test/acme/evals/runs/r1/compare?with=acme%2Fevals%2Fr2');
		render(ComparePage, {
			data: { ...PAIR, a: run('r1', 'olmo'), b: run('r2'), compared: Promise.resolve(answer) }
		} as never);
		const row = screen.getByRole('row').filter({ hasText: 'arc_easy' });
		await expect.element(row).toBeVisible();
		expect(
			row
				.getByRole('cell')
				.all()
				.slice(1)
				.map((c) => c.element().textContent!.trim())
		).toEqual(['5', '60.0%', '40.0%', '+20.0', '1', '1', '2', '1']);
		// The items start on the first task with docs only A got right.
		await expect.element(screen.getByRole('alert')).toHaveTextContent(/schema 10/);
		await expect.element(screen.getByText('Mercury_1 Mercury_2')).toBeVisible();
		await screen.getByRole('radio', { name: /Only B right/ }).click();
		await expect.element(screen.getByText('Mercury_3')).toBeVisible();
		// The link follows the list, beside the pair (028 D200).
		expect(page.url.search).toBe('?with=acme%2Fevals%2Fr2&task=arc_easy&keep=only_b');
		// A task clicked in the table opens its items, in the group chosen when it has docs there.
		await row.click();
		expect(page.url.search).toBe('?with=acme%2Fevals%2Fr2&task=arc_easy&keep=only_b');
		await expect.element(screen.getByText('Mercury_3')).toBeVisible();
		await expect.element(screen.getByText('Scored by A only')).toBeVisible();
		await expect.element(screen.getByRole('button', { name: /olmo/ })).toBeVisible();
	});

	it('sorts the counts by any column, its lead tinted by sign', async () => {
		noText();
		resetApp('http://flock.test/acme/evals/runs/r1/compare?with=acme%2Fevals%2Fr2');
		// piqa: A 0.2, B 0.6, so B leads by 40 points; arc_easy: A leads by 20.
		const piqa = { ...DIFF.tasks[0], task: 'piqa', only_a: [], only_b: ['p1', 'p2'] };
		render(ComparePage, {
			data: {
				...PAIR,
				a: run('r1', 'olmo'),
				b: run('r2'),
				compared: Promise.resolve({
					diff: { ...DIFF, tasks: [...DIFF.tasks, piqa] },
					refusal: null
				})
			}
		} as never);
		const order = () =>
			screen
				.getByRole('row')
				.all()
				.map((r) => r.element().textContent!)
				.filter((t) => /arc_easy|piqa/.test(t) && !t.includes('All compared'))
				.map((t) => (t.includes('piqa') ? 'piqa' : 'arc_easy'));
		await expect.element(screen.getByRole('button', { name: 'Δ points' })).toBeVisible();
		expect(order()).toEqual(['arc_easy', 'piqa']);

		// Largest first, then flipped; the header says which way.
		await screen.getByRole('button', { name: 'Δ points' }).click();
		expect(order()).toEqual(['arc_easy', 'piqa']);
		const sorted = () =>
			screen.getByRole('button', { name: 'Δ points' }).element().closest('th')!.ariaSort;
		expect(sorted()).toBe('descending');
		await screen.getByRole('button', { name: 'Δ points' }).click();
		expect(order()).toEqual(['piqa', 'arc_easy']);
		expect(sorted()).toBe('ascending');
		// A task's name sorts A to Z first.
		await screen
			.getByRole('columnheader')
			.getByRole('button', { name: 'Task', exact: true })
			.click();
		expect(order()).toEqual(['arc_easy', 'piqa']);

		// A's lead tinted green, B's red, the larger the stronger.
		const lead = (task: string) =>
			screen
				.getByRole('row')
				.filter({ hasText: task })
				.getByText(/^[+−]\d/)
				.element()
				.getAttribute('style')!;
		expect(lead('arc_easy')).toContain('--state-finished');
		expect(lead('piqa')).toContain('--destructive) 35%');
	});

	it('says why a pair can’t be compared', async () => {
		const refusal = 'different instrument: provenance.dtype is float32 in a, bfloat16 in b';
		render(ComparePage, {
			data: {
				...PAIR,
				a: run('r1'),
				b: run('r2'),
				compared: Promise.resolve({ diff: null, refusal })
			}
		} as never);
		// One plain sentence; Flock's own reason stays in the hint.
		await expect
			.element(screen.getByRole('alert'))
			.toHaveTextContent('These runs were evaluated with different settings');
		expect(document.body.textContent).not.toContain('provenance');
	});

	it('loads a linked task’s items before the diff lands', async () => {
		noText();
		const url = 'http://flock.test/acme/evals/runs/r1/compare?with=acme%2Fevals%2Fr2';
		resetApp(`${url}&task=arc_easy&keep=only_b`);
		const { promise: compared, resolve: land } = Promise.withResolvers<typeof answer>();
		render(ComparePage, { data: { ...PAIR, a: run('r1'), b: run('r2'), compared } } as never);
		await expect.element(screen.getByRole('status')).toHaveTextContent(/Comparing/);
		// The items asked Flock for the linked cell at once (here: a run without text), beside the
		// suite row's own request.
		await expect.element(screen.getByRole('alert')).toHaveTextContent(/schema 10/);
		const asked = vi.mocked(fetch).mock.calls.map(([url]) => String(url));
		expect(asked.some((url) => /task=arc_easy&keep=only_b/.test(url))).toBe(true);
		land(answer);
		await expect.element(screen.getByRole('heading', { name: /1 tasks compared/ })).toBeVisible();
		await expect.element(screen.getByText('Mercury_3')).toBeVisible();
	});

	// An eval run beside a training run (`r1` against the pilot, which logged scores only).
	const full = (id: string, name: string) =>
		({ ...run(id, name), config: {}, summary: {}, history_keys: [], system_keys: [] }) as RunDetail;
	const lone = (side: 'a' | 'b' | null) => ({
		...PAIR,
		a: full('r1', 'olmo'),
		b: full('t1', 'pilot'),
		compared: null,
		single: side && { side, tasks: itemTasks(RESULTS), trained: true },
		scores: {
			a: { source: 'eval', members: {}, step: null, steps: [], values: {} },
			b: { source: 'training', members: {}, step: 200, steps: [200], values: {} },
			percent: []
		},
		curves: null
	});

	it('offers the eval side’s items beside a training run, without opening on them', async () => {
		noText();
		resetApp('http://flock.test/evals/acme/compare?a=evals/r1&b=evals/t1');
		render(ComparePage, { data: lone('a') } as never);
		await expect.element(screen.getByRole('tab', { name: 'Items' })).toBeVisible();
		await expect
			.element(screen.getByRole('tab', { name: 'Scores' }))
			.toHaveAttribute('aria-selected', 'true');
	});

	it('shows the eval side’s items, the training side blank, under one plain line', async () => {
		noText();
		resetApp('http://flock.test/evals/acme/compare?a=evals/r1&b=evals/t1&tab=items');
		render(ComparePage, { data: lone('a') } as never);
		await expect
			.element(screen.getByText(/pilot is a training run: it logged scores during training/))
			.toBeVisible();
		await expect.element(screen.getByRole('heading', { name: 'Items of olmo' })).toBeVisible();
		// One run's keeps, counted as on its own page; the items ask for r1 alone.
		await expect.element(screen.getByRole('radio', { name: /Wrong/ })).toHaveTextContent('469');
		const asked = vi.mocked(fetch).mock.calls.map(([url]) => String(url));
		expect(asked.length).toBeGreaterThan(0);
		expect(asked.every((url) => url.startsWith('/api/projects/acme/evals/runs/r1/'))).toBe(true);
	});

	it('offers no items when neither run has any', async () => {
		resetApp('http://flock.test/evals/acme/compare?a=evals/r1&b=evals/t1&tab=items');
		render(ComparePage, { data: lone(null) } as never);
		await expect.element(screen.getByRole('tab', { name: 'Scores' })).toBeVisible();
		expect(screen.getByRole('tab', { name: 'Items' }).all()).toHaveLength(0);
	});
});
