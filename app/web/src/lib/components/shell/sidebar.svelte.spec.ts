import { beforeEach, describe, expect, it, vi } from 'vitest';
import { page as screen } from 'vitest/browser';
import { render } from 'vitest-browser-svelte';
import '../../../routes/layout.css';
import { page, resetApp } from '#lib/testing/app.svelte.ts';
import type { ProjectInfo } from '#lib/types.ts';
import Sidebar from '#lib/testing/SidebarHarness.svelte';

vi.mock('$app/forms', () => import('#lib/testing/app.svelte.ts'));
vi.mock('$app/navigation', () => import('#lib/testing/app.svelte.ts'));
vi.mock('$app/state', () => import('#lib/testing/app.svelte.ts'));

const BERT: ProjectInfo = {
	entity: 'acme',
	name: 'bert',
	description: null,
	created_at: 1,
	updated_at: 2,
	run_count: 3,
	active_run_count: 0,
	column_count: 0,
	visibility: 'public',
	created_by: null
};

const ADA = { id: 7, name: 'Ada', email: 'ada@other.test', is_superadmin: false, avatar_url: null };
const OTHER = { name: 'other', display_name: 'Other', role: 'member' as const, avatar_url: null };

/** acme's runs, or its project bert's page at `route`, seen by `me` (null: signed out). */
async function open(me: typeof ADA | null, route: string | null = null) {
	// Wide, so the sidebar shows beside the page rather than as a closed drawer.
	await screen.viewport(1280, 800);
	const url = route ? 'http://flock.test/acme/bert?view=charts' : 'http://flock.test/acme';
	resetApp(url, { shell: { me }, user: me });
	Object.assign(page, {
		params: route ? { entity: 'acme', project: 'bert' } : { entity: 'acme' },
		route: { id: route ?? '/(app)/[entity]' }
	});
}

const link = (name: string) => screen.getByRole('link', { name, exact: true });

describe('the sidebar from outside the org', () => {
	beforeEach(() => open(null));

	it('signed out: the org, its public projects, and a Sign in button', async () => {
		render(Sidebar, {
			org: 'acme',
			orgs: [],
			projects: [BERT],
			s3: true,
			access: 'public',
			orgName: 'Acme',
			orgAvatar: null,
			signedIn: false
		});
		await expect.element(link('Acme')).toBeVisible();
		expect(link('Acme').element().getAttribute('href')).toBe('/acme');
		await expect.element(screen.getByRole('heading', { name: 'Public projects' })).toBeVisible();
		await expect.element(link('bert')).toBeVisible();
		await expect.element(link('Sign in')).toBeVisible();
		expect(link('Sign in').element().getAttribute('href')).toBe('/login?next=%2Facme');
		// None of the members' pages, nothing to change, and nobody's account.
		for (const name of ['Runs', 'Datasets', 'Models', 'Storage'])
			await expect.element(link(name)).not.toBeInTheDocument();
		await expect
			.element(screen.getByRole('button', { name: 'New project' }))
			.not.toBeInTheDocument();
		await expect
			.element(screen.getByRole('button', { name: 'bert actions' }))
			.not.toBeInTheDocument();
	});

	it('signed in elsewhere: the same, with their account menu and orgs', async () => {
		await open(ADA);
		render(Sidebar, {
			org: 'acme',
			orgs: [OTHER],
			projects: [BERT],
			s3: true,
			access: 'public',
			orgName: 'Acme',
			orgAvatar: null,
			signedIn: true
		});
		await expect.element(link('Acme')).toBeVisible();
		await expect.element(link('bert')).toBeVisible();
		// Home was folded into Runs: the visitor's way back is the wordmark.
		for (const name of ['Home', 'Runs', 'Datasets', 'Models', 'Storage', 'Sign in'])
			await expect.element(link(name)).not.toBeInTheDocument();
		// The switcher names their own orgs, not the one visited.
		const menu = screen.getByRole('button', { name: 'No organization, signed in as Ada' });
		await expect.element(menu).toBeVisible();
		await expect.element(menu.getByText('ada@other.test')).toBeVisible();
		await menu.click();
		await expect.element(screen.getByRole('menuitem', { name: 'Other' })).toBeVisible();
		await expect.element(screen.getByRole('menuitem', { name: 'Sign out' })).toBeVisible();
	});
});

describe('the sidebar for members', () => {
	it('has the org’s pages and its project actions', async () => {
		await open(ADA);
		render(Sidebar, {
			org: 'acme',
			orgs: [{ ...OTHER, name: 'acme', display_name: 'Acme' }],
			projects: [BERT],
			s3: true,
			access: 'member',
			signedIn: true
		});
		for (const name of ['Runs', 'Datasets', 'Models', 'Storage'])
			await expect.element(link(name)).toBeVisible();
		await expect.element(screen.getByRole('heading', { name: 'Projects' })).toBeVisible();
		await expect.element(screen.getByRole('button', { name: 'New project' })).toBeVisible();
		await expect.element(screen.getByRole('button', { name: 'bert actions' })).toBeInTheDocument();
		await expect.element(link('Sign in')).not.toBeInTheDocument();
	});

	it('lists pinned projects first, in pin order, and pins from the row', async () => {
		await open(ADA);
		const project = (name: string, updated_at: number, pinned_at: number | null = null) => ({
			...BERT,
			name,
			updated_at,
			pinned_at
		});
		// The loader sorts by latest activity; pins lead whatever their activity.
		const projects = [
			project('fresh', 9),
			project('later-pin', 5, 20),
			project('older', 3),
			project('first-pin', 1, 10)
		];
		// Still on its way: the row shows pinned before the sidebar's data comes back.
		const fetch = vi.spyOn(globalThis, 'fetch').mockReturnValue(new Promise(() => {}));
		render(Sidebar, {
			org: 'acme',
			orgs: [{ ...OTHER, name: 'acme', display_name: 'Acme' }],
			projects,
			s3: true,
			access: 'member',
			signedIn: true
		});
		const order = () =>
			[...document.querySelectorAll('nav ul a, aside ul a, ul a')]
				.map((a) => a.textContent?.trim())
				.filter((t) => projects.some((p) => p.name === t));
		await expect.element(link('first-pin')).toBeVisible();
		expect(order()).toEqual(['first-pin', 'later-pin', 'fresh', 'older']);

		await screen.getByRole('button', { name: 'Pin older' }).click();
		expect(order()).toEqual(['first-pin', 'later-pin', 'older', 'fresh']);
		expect(fetch).toHaveBeenCalledWith('/api/projects/acme/older/pin', { method: 'PUT' });
		await screen.getByRole('button', { name: 'Unpin first-pin' }).click();
		expect(fetch).toHaveBeenCalledWith('/api/projects/acme/first-pin/pin', { method: 'DELETE' });
		fetch.mockRestore();
	});
});

describe('the sidebar on a project’s pages (D169)', () => {
	const member = {
		org: 'acme',
		orgs: [{ ...OTHER, name: 'acme', display_name: 'Acme' }],
		projects: [BERT],
		s3: true,
		access: 'member' as const,
		signedIn: true
	};
	const panel = () => screen.getByRole('group', { name: 'Project bert' });
	const href = (name: string) =>
		panel().getByRole('link', { name, exact: true }).element().getAttribute('href');

	it('opens the project in place: its runs, datasets and models, one step in', async () => {
		await open(ADA, '/(app)/[entity]/[project]/models/[...path]');
		render(Sidebar, member);
		expect([href('Runs'), href('Datasets'), href('Models')]).toEqual([
			'/acme/bert',
			'/acme/bert/datasets',
			'/acme/bert/models'
		]);
		await expect
			.element(panel().getByRole('link', { name: 'Models' }))
			.toHaveAttribute('aria-current', 'page');
		// The org's pages stay where they were: the sidebar doesn't change shape.
		await expect.element(link('Storage')).toBeVisible();
		expect(link('Storage').element().closest('[inert]')).toBeNull();
	});

	it('marks Runs on a run’s page, and shows outsiders only the runs', async () => {
		await open(null, '/(app)/[entity]/[project]/runs/[run]');
		render(Sidebar, { ...member, orgs: [], access: 'public', orgName: 'Acme', signedIn: false });
		await expect
			.element(panel().getByRole('link', { name: 'Runs' }))
			.toHaveAttribute('aria-current', 'page');
		expect(link('Acme').element().getAttribute('href')).toBe('/acme');
		await expect.element(panel().getByRole('link', { name: 'Datasets' })).not.toBeInTheDocument();
		await expect.element(panel().getByRole('link', { name: 'Models' })).not.toBeInTheDocument();
	});

	it('lists Ungrouped runs under Groups only while some runs are in no group', async () => {
		const groups = (ungrouped_count: number) => ({
			groups: [],
			ungrouped_count,
			best_key: null,
			best_order: null,
			assistant: false
		});
		await open(ADA, '/(app)/[entity]/[project]/groups');
		page.data = { ...page.data, groups: groups(4) };
		const { unmount } = render(Sidebar, member);
		await expect.element(panel().getByRole('link', { name: /Ungrouped runs/ })).toBeVisible();
		unmount();

		await open(ADA, '/(app)/[entity]/[project]/groups');
		page.data = { ...page.data, groups: groups(0) };
		render(Sidebar, member);
		await expect.element(panel().getByRole('link', { name: /^Groups/ })).toBeVisible();
		await expect
			.element(panel().getByRole('link', { name: /Ungrouped runs/ }))
			.not.toBeInTheDocument();
	});

	it('keeps a project opened above the one in view open, so no row moves under the pointer', async () => {
		await open(ADA, '/(app)/[entity]/[project]');
		page.params = { entity: 'acme', project: 'alpha' };
		render(Sidebar, { ...member, projects: [{ ...BERT, name: 'alpha', updated_at: 9 }, BERT] });
		const pages = (name: string) => screen.getByRole('group', { name: `Project ${name}` });
		await expect.element(pages('alpha')).toBeVisible();
		// Down the list: alpha, above, stays as it was.
		page.params = { entity: 'acme', project: 'bert' };
		await expect.element(pages('bert')).toBeVisible();
		await expect.element(pages('alpha')).toBeVisible();
		await expect
			.element(pages('alpha').getByRole('link', { name: 'Runs' }))
			.not.toHaveAttribute('aria-current');
		// Up the list: bert, below, folds.
		page.params = { entity: 'acme', project: 'alpha' };
		await expect.element(pages('bert')).not.toBeInTheDocument();
		await expect.element(pages('alpha')).toBeVisible();
	});

	it('stays on the org’s panel elsewhere', async () => {
		await open(ADA);
		render(Sidebar, member);
		await expect.element(link('Storage')).toBeVisible();
		expect(link('Storage').element().closest('[inert]')).toBeNull();
		await expect.element(screen.getByRole('group', { name: /^Project/ })).not.toBeInTheDocument();
	});
});
