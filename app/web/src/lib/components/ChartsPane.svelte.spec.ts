import { afterEach, expect, it, vi } from 'vitest';
import { page } from 'vitest/browser';
import { render } from 'vitest-browser-svelte';
import '../../routes/layout.css';
import { runWorkspace } from '#lib/data/run.ts';
import { encode } from '#lib/data/snapshot.fixture.ts';
import WorkspaceHarness from '#lib/testing/WorkspaceHarness.svelte';
import type { RunDetail } from '#lib/types.ts';
import ChartsPane from './ChartsPane.svelte';

afterEach(() => vi.unstubAllGlobals());

it('warms nearby history after the first chart without mounting or rereading the next card', async () => {
	await page.viewport(700, 650);
	const keys = Array.from({ length: 18 }, (_, i) => `section${i}/loss`);
	const data = runWorkspace(
		{
			entity: 'acme',
			project: 'bert',
			id: 'r',
			state: 'running',
			history_keys: keys,
			history_line_count: 2,
			system_keys: ['system.cpu'],
			system_line_count: 2
		} as RunDetail,
		null,
		0
	);
	const first = Promise.withResolvers<void>();
	const batches: string[][] = [];
	vi.stubGlobal('fetch', async (url: string) => {
		const params = new URL(url, location.origin).searchParams;
		const metrics = params.getAll('keys');
		batches.push(metrics);
		if (batches.length === 1) await first.promise;
		return new Response(
			encode({
				runs: [{ id: 'r', name: 'r', ordinal: 0, state: 'running', lines: 2, system_lines: 2 }],
				columns: [],
				numeric: {},
				text: {},
				metrics,
				series: metrics.map(() => ({ x: [0, 1], y: [1, 2] }))
			})
		);
	});
	render(WorkspaceHarness, {
		props: {
			data,
			component: ChartsPane,
			props: {
				shown: true,
				active: true,
				deferCards: true,
				beside: false,
				pack: false,
				panelHref: () => '/'
			}
		}
	});

	await vi.waitFor(() => expect(batches).toHaveLength(1));
	const frames = () =>
		new Promise<void>((done) => requestAnimationFrame(() => requestAnimationFrame(() => done())));
	await frames();
	expect(batches).toHaveLength(1);
	first.resolve();
	await vi.waitFor(() => expect(batches.length).toBeGreaterThan(1));
	expect(batches.flat().length).toBeLessThan(keys.length);
	const next = batches[1][0];
	const cell = page.getByRole('link', { name: next, exact: true }).element().parentElement!;
	expect(cell.querySelector('canvas')).toBeNull();
	cell.scrollIntoView({ block: 'center' });
	await vi.waitFor(() => expect(cell.querySelector('canvas')).not.toBeNull());
	await frames();
	expect(batches.flat().filter((key) => key === next)).toHaveLength(1);
	expect(batches.flat()).not.toContain('system.cpu');
});
