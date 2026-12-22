import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { page as screen, userEvent } from 'vitest/browser';
import { render } from 'vitest-browser-svelte';
import '../../routes/layout.css';
import { goto, preloadData, resetApp } from '#lib/testing/app.svelte.ts';
import PaletteHarness from '#lib/testing/PaletteHarness.svelte';
import { pageRunViews, preloadPlace } from './context.svelte.ts';

vi.mock('$app/navigation', () => import('#lib/testing/app.svelte.ts'));
vi.mock('$app/state', () => import('#lib/testing/app.svelte.ts'));

const project = (name: string) => ({
	entity: 'acme',
	name,
	description: null,
	created_at: 1,
	updated_at: 2,
	run_count: 2,
	active_run_count: 0,
	column_count: 0,
	visibility: 'private',
	created_by: 7
});

/** Flock's answers: bert's groups and runs, as the palette asks for them (runs searched by name). */
function answer(url: string, init?: RequestInit): unknown {
	if (url.endsWith('/projects/acme/bert/groups'))
		return { groups: [{ id: 4, name: 'Seeds', color: '#36f' }], ungrouped_count: 0 };
	if (url.endsWith('/projects/acme/bert/runs/query')) {
		const body = JSON.stringify(JSON.parse(String(init?.body ?? '{}')).filter ?? '');
		const q = /\(\?i\)([\w-]+)/.exec(body)?.[1]?.toLowerCase() ?? '';
		const runs = [
			['r1', 'lr-sweep-1'],
			['r2', 'lr-sweep-2']
		].filter(([, n]) => n.includes(q));
		return {
			ids: runs.map(([id]) => id),
			data: { display_name: runs.map(([, n]) => n), job_type: runs.map(() => 'train') }
		};
	}
	return null;
}

beforeEach(async () => {
	await screen.viewport(1280, 800);
	resetApp('http://flock.test/acme', {
		shell: { access: 'member', org: 'acme', s3: false, projects: [project('bert')] }
	});
	vi.stubGlobal(
		'fetch',
		vi.fn(
			async (url: string, init?: RequestInit) =>
				new Response(JSON.stringify(answer(url, init)), { status: 200 })
		)
	);
});
afterEach(() => vi.unstubAllGlobals());

/** The chip of a level opened in the palette. */
const chip = (name: string) => screen.getByRole('list', { name: 'Levels' }).getByText(name);

describe("the palette with the app's rows", () => {
	it('shows a place opened before at once, while Flock is read again', async () => {
		render(PaletteHarness, { org: 'acme' });
		await userEvent.keyboard('bert');
		await userEvent.keyboard('{Tab}');
		await expect.element(screen.getByRole('option', { name: /lr-sweep-2/ })).toBeVisible();
		await userEvent.keyboard('{Backspace}');

		// Flock stops answering: bert's runs are still there, as kept.
		vi.stubGlobal(
			'fetch',
			vi.fn(() => new Promise(() => {}))
		);
		await userEvent.keyboard('{Tab}');
		await expect.element(screen.getByRole('option', { name: /lr-sweep-2/ })).toBeVisible();
	});

	it('opens a project in place with Tab, goes back up with Backspace, and goes with Enter', async () => {
		render(PaletteHarness, { org: 'acme' });
		const field = screen.getByRole('combobox', { name: 'Search or jump to' });
		await expect.element(field).toHaveFocus();

		await userEvent.keyboard('bert');
		await expect.element(screen.getByRole('option', { name: /bert/ })).toBeVisible();
		// Filtered: the places listed ahead of the projects are gone, so bert is the row Tab opens.
		await expect.element(screen.getByRole('option', { name: /^Home/ })).not.toBeInTheDocument();
		await userEvent.keyboard('{Tab}');

		// Inside: a chip for the project, its groups, then its runs.
		await expect.element(chip('bert')).toBeVisible();
		await expect.element(screen.getByRole('option', { name: /Seeds/ })).toBeVisible();
		await expect.element(screen.getByRole('option', { name: /lr-sweep-2/ })).toBeVisible();
		await expect.element(screen.getByText('Back')).toBeVisible();

		await userEvent.keyboard('{Backspace}');
		await expect.element(chip('bert')).not.toBeInTheDocument();
		await expect.element(screen.getByRole('option', { name: /^bert/ })).toBeVisible();

		await userEvent.keyboard('{Tab}');
		await expect.element(screen.getByRole('option', { name: /lr-sweep-1/ })).toBeVisible();
		await userEvent.keyboard('lr-sweep-2{Enter}');
		expect(goto).toHaveBeenLastCalledWith('/acme/bert/runs/r2');
	});

	it('opens a run in place with Tab, listing its pages', async () => {
		render(PaletteHarness, { org: 'acme' });
		await expect.element(screen.getByRole('combobox', { name: 'Search or jump to' })).toHaveFocus();
		await userEvent.keyboard('bert');
		await expect.element(screen.getByRole('option', { name: /bert/ })).toBeVisible();
		// Filtered: the places listed ahead of the projects are gone, so bert is the row Tab opens.
		await expect.element(screen.getByRole('option', { name: /^Home/ })).not.toBeInTheDocument();
		await userEvent.keyboard('{Tab}');
		await expect.element(screen.getByRole('option', { name: /lr-sweep-1/ })).toBeVisible();
		await userEvent.keyboard('lr-sweep-2');
		await expect
			.element(screen.getByRole('option', { name: /lr-sweep-1/ }))
			.not.toBeInTheDocument();
		await userEvent.keyboard('{Tab}');

		await expect.element(chip('lr-sweep-2')).toBeVisible();
		await expect.element(screen.getByRole('option', { name: /Charts/ })).toBeVisible();
		await expect.element(screen.getByRole('option', { name: /Logs/ })).toBeVisible();
		await expect.element(screen.getByRole('option', { name: /Files/ })).toBeVisible();
		// A training run has no Results or Compare.
		await expect.element(screen.getByRole('option', { name: /Results/ })).not.toBeInTheDocument();
		await userEvent.keyboard('logs{Enter}');
		expect(goto).toHaveBeenLastCalledWith('/acme/bert/runs/r2?tab=logs');
	});

	it("offers a run's metrics to pin on its page, whose curves arrive as bytes", async () => {
		resetApp('http://flock.test/acme/bert/runs/r1', {
			shell: { access: 'member', org: 'acme', s3: false, projects: [project('bert')] },
			run: {
				id: 'r1',
				entity: 'acme',
				project: 'bert',
				display_name: 'lr-sweep-1',
				history_keys: ['_step', 'train/loss', 'lr']
			},
			history: new ArrayBuffer(8)
		});
		render(PaletteHarness, { org: 'acme' });
		await userEvent.keyboard('pin a metric');
		await expect
			.element(screen.getByRole('option', { name: /Pin a metric to Home/ }))
			.toBeVisible();
		await userEvent.keyboard('{Tab}');

		await expect.element(chip('Pin')).toBeVisible();
		await expect.element(screen.getByRole('option', { name: 'train/loss' })).toBeVisible();
		await expect.element(screen.getByRole('option', { name: 'lr', exact: true })).toBeVisible();
		await expect.element(screen.getByRole('option', { name: /_step/ })).not.toBeInTheDocument();
	});

	it('leaves the run views to a page that offers its own', async () => {
		render(PaletteHarness, { org: 'acme' });
		await userEvent.keyboard('failed runs');
		await expect.element(screen.getByRole('option', { name: /^Failed runs/ })).toBeVisible();

		pageRunViews.count++;
		await expect
			.element(screen.getByRole('option', { name: /^Failed runs/ }))
			.not.toBeInTheDocument();
		pageRunViews.count--;
		await expect.element(screen.getByRole('option', { name: /^Failed runs/ })).toBeVisible();
	});
	it("reads a project's groups once while its runs are searched", async () => {
		render(PaletteHarness, { org: 'acme' });
		await expect.element(screen.getByRole('combobox', { name: 'Search or jump to' })).toHaveFocus();
		await userEvent.keyboard('bert');
		await expect.element(screen.getByRole('option', { name: /^Home/ })).not.toBeInTheDocument();
		await userEvent.keyboard('{Tab}');
		await expect.element(screen.getByRole('option', { name: /lr-sweep-1/ })).toBeVisible();
		await userEvent.keyboard('lr-sweep-2');
		await expect
			.element(screen.getByRole('option', { name: /lr-sweep-1/ }))
			.not.toBeInTheDocument();

		const reads = (path: string) =>
			vi.mocked(fetch).mock.calls.filter(([url]) => String(url).endsWith(path)).length;
		// The runs are read again once typing pauses; the groups are not.
		await expect.poll(() => reads('/bert/runs/query')).toBeGreaterThan(1);
		expect(reads('/bert/groups')).toBe(1);
	});

	it("finds a project by its description's first sentence, not the rest", async () => {
		resetApp('http://flock.test/acme', {
			shell: {
				access: 'member',
				org: 'acme',
				s3: false,
				projects: [{ ...project('bert'), description: 'Imprint sweeps. ' + 'zebra '.repeat(2000) }]
			}
		});
		render(PaletteHarness, { org: 'acme' });
		await expect.element(screen.getByRole('combobox', { name: 'Search or jump to' })).toHaveFocus();
		await userEvent.keyboard('imprint');
		await expect.element(screen.getByRole('option', { name: /^bert/ })).toBeVisible();
		await userEvent.keyboard('{Control>}a{/Control}zebra');
		await expect.element(screen.getByRole('option', { name: /^bert/ })).not.toBeInTheDocument();
	});
});

describe('preloadPlace', () => {
	it("reads Flock's own pages ahead and leaves other sites alone", () => {
		preloadPlace('/acme/bert');
		preloadPlace('https://canopy.cerulean.works/slurm');
		preloadPlace('//elsewhere.test/x');
		expect(preloadData).toHaveBeenCalledTimes(1);
		expect(preloadData).toHaveBeenCalledWith('/acme/bert');
	});
});
