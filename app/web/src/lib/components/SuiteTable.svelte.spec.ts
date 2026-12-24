import { createRawSnippet } from 'svelte';
import { describe, expect, it } from 'vitest';
import { render } from 'vitest-browser-svelte';
import type { Scale } from '#lib/eval-table.ts';
import SuiteTable from './SuiteTable.svelte';

describe('SuiteTable', () => {
	it("heads a task's metric that is no suite's scale with the metric's name", async () => {
		const screen = await render(SuiteTable, {
			// Flock sends the metric's own name as the scale of a column named by hand.
			table: { columns: { 'genqa/f1': { scale: 'f1' as Scale, children: [] } }, top: ['genqa/f1'] },
			shown: [{ suite: 'genqa/f1', depth: 0 }],
			rows: [
				{
					key: 'x',
					cells: { 'genqa/f1': { value: 0.4, rank: 1, heat: null, otherHash: null } },
					meanRank: 1
				}
			],
			open: new Set<string>(),
			sort: null,
			onsort: () => {},
			nameHeader: 'Model',
			meanCaption: 'mean rank',
			meanHelp: '',
			name: createRawSnippet(() => ({ render: () => '<span>x</span>' }))
		});

		await expect.element(screen.getByText('f1', { exact: true })).toBeVisible();
	});
});
