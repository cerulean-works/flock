import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { page as screen, userEvent } from 'vitest/browser';
import { render } from 'vitest-browser-svelte';
import '../../routes/layout.css';
import { runWorkspace } from '#lib/data/run.ts';
import { app, page, resetApp } from '#lib/testing/app.svelte.ts';
import WorkspaceHarness from '#lib/testing/WorkspaceHarness.svelte';
import type { ProjectInfo, RunDetail } from '#lib/types.ts';
import DeleteProjectDialog from './DeleteProjectDialog.svelte';
import MoveRunsDialog from './MoveRunsDialog.svelte';
import ProjectDialog from './ProjectDialog.svelte';
import RunsTable from './RunsTable.svelte';

vi.mock('$app/forms', () => import('#lib/testing/app.svelte.ts'));
vi.mock('$app/navigation', () => import('#lib/testing/app.svelte.ts'));
vi.mock('$app/state', () => import('#lib/testing/app.svelte.ts'));

const project = (name: string, visibility: ProjectInfo['visibility']): ProjectInfo => ({
	entity: 'acme',
	name,
	description: null,
	created_at: 1,
	updated_at: 2,
	run_count: 3,
	active_run_count: 0,
	column_count: 0,
	visibility,
	created_by: 7
});

/** The page's viewer: what they may do in acme, signed in as user ``me``. */
const viewing = (access: 'admin' | 'member' | 'public', me: number | null = null) =>
	resetApp('http://flock.test/acme/bert', { shell: { access, me: me && { id: me } } });

const sent = () => app.sent.map((s) => ({ action: s.action, ...Object.fromEntries(s.form) }));

/** Answers the form actions a confirmation posts by hand, and records what each sent. */
function posted() {
	const posts: Record<string, FormDataEntryValue>[] = [];
	vi.stubGlobal(
		'fetch',
		vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
			posts.push({ action: String(input), ...Object.fromEntries(init!.body as FormData) });
			return Response.json({ type: 'success', status: 200, data: {} });
		})
	);
	return posts;
}

afterEach(() => vi.unstubAllGlobals());

describe('a project’s visibility', () => {
	it('is set by admins in its settings, confirming before it goes public', async () => {
		viewing('admin');
		const posts = posted();
		render(ProjectDialog, { open: true, entity: 'acme', project: project('bert', 'private') });
		const section = screen.getByRole('group', { name: 'Visibility' });
		await expect.element(section.getByRole('radio', { name: /Private/ })).toBeChecked();
		await section.getByRole('radio', { name: /Public/ }).click();
		await screen.getByRole('button', { name: 'Save' }).click();

		const confirm = screen.getByRole('alertdialog');
		await expect.element(confirm.getByText('Make bert public?')).toBeVisible();
		await expect
			.element(
				confirm.getByText(
					'Anyone with the link will be able to see every run in this project, including configs, files and logs, and every comment written so far. Check that none of them hold secrets.'
				)
			)
			.toBeVisible();
		expect(posts).toEqual([]);
		await confirm.getByRole('button', { name: 'Make public' }).click();
		await vi.waitFor(() =>
			expect(posts).toEqual([
				{
					action: '/acme?/update',
					project: 'bert',
					from: 'list',
					name: 'bert',
					description: '',
					visibility: 'public'
				}
			])
		);
	});

	it('goes private without asking', async () => {
		viewing('admin');
		render(ProjectDialog, { open: true, entity: 'acme', project: project('bert', 'public') });
		const section = screen.getByRole('group', { name: 'Visibility' });
		await expect.element(section.getByRole('radio', { name: /Public/ })).toBeChecked();
		await section.getByRole('radio', { name: /Private/ }).click();
		await screen.getByRole('button', { name: 'Save' }).click();
		await vi.waitFor(() =>
			expect(sent()).toMatchObject([{ action: '/acme?/update', visibility: 'private' }])
		);
		await expect.element(screen.getByRole('alertdialog')).not.toBeInTheDocument();
	});

	it('isn’t offered to members who didn’t create the project', async () => {
		viewing('member', 8);
		render(ProjectDialog, { open: true, entity: 'acme', project: project('bert', 'private') });
		await expect.element(screen.getByLabelText('Name')).toBeVisible();
		await expect.element(screen.getByRole('group', { name: 'Visibility' })).not.toBeInTheDocument();
	});

	it('is set by the member who created the project, who can’t edit anything else', async () => {
		viewing('member', 7);
		const posts = posted();
		render(ProjectDialog, { open: true, entity: 'acme', project: project('bert', 'private') });
		await expect.element(screen.getByLabelText('Name')).toBeDisabled();
		await expect.element(screen.getByLabelText(/Description/)).toBeDisabled();
		await expect
			.element(screen.getByText('Only admins of acme can rename it or change its description.'))
			.toBeVisible();
		await screen
			.getByRole('group', { name: 'Visibility' })
			.getByRole('radio', { name: /Public/ })
			.click();
		await screen.getByRole('button', { name: 'Save' }).click();
		await screen.getByRole('alertdialog').getByRole('button', { name: 'Make public' }).click();
		await vi.waitFor(() =>
			expect(posts).toEqual([
				{
					action: '/acme?/update',
					project: 'bert',
					from: 'list',
					name: 'bert',
					visibility: 'public'
				}
			])
		);
	});
});

const RUN = {
	id: 'abc123',
	entity: 'acme',
	project: 'bert',
	display_name: 'warm-sun-1',
	state: 'finished',
	created_at: 1_790_000_000,
	updated_at: 1_790_000_100,
	heartbeat_at: null,
	tags: [],
	group: null,
	job_type: null,
	notes: null,
	description: null,
	host: null,
	program: null,
	commit: null,
	sweep: null,
	exitcode: 0,
	owner: null,
	gpu_type: null,
	gpu_count: null,
	gpu_detected: { type: null, count: null },
	gpu_hours: 0,
	runtime: 100,
	cost: null,
	config: {},
	summary: {},
	history_keys: [],
	system_keys: [],
	history_line_count: 0,
	system_line_count: 0,
	log_line_count: 0
} satisfies RunDetail;

const workspace = () => runWorkspace(RUN, null, 1_790_000_200);

describe('moving runs', () => {
	beforeEach(() => {
		viewing('member');
		vi.stubGlobal(
			'fetch',
			vi.fn(async () =>
				Response.json({
					projects: [project('bert', 'private'), project('gpt', 'public'), project('t5', 'private')]
				})
			)
		);
	});

	it('warns that runs moved into a public project become public', async () => {
		render(WorkspaceHarness, {
			props: {
				data: workspace(),
				component: MoveRunsDialog,
				dialog: { kind: 'move', ids: ['abc123'] }
			}
		});
		const warning = screen.getByText(/The runs you move will be public\./);
		await expect.element(screen.getByRole('dialog')).toBeVisible();
		await screen.getByLabelText('Project').click();
		await screen.getByRole('option', { name: /t5/ }).click();
		await expect.element(warning).not.toBeInTheDocument();
		await screen.getByLabelText('Project').click();
		await screen.getByRole('option', { name: /gpt/ }).click();
		await expect.element(warning).toBeVisible();
	});
});

describe('deleting a project (D167)', () => {
	const asked: string[] = [];
	const answering = (storage: unknown, status = 200) => {
		asked.length = 0;
		vi.stubGlobal(
			'fetch',
			vi.fn(async (url: string) => {
				asked.push(url);
				return Response.json(storage, { status });
			})
		);
	};

	it('says which datasets and models go with it, linking to each tab', async () => {
		viewing('member');
		answering({ datasets: 3, models: 12, bytes: 412 * 1024 ** 3 });
		render(DeleteProjectDialog, {
			open: true,
			entity: 'acme',
			project: project('my run', 'private')
		});
		await expect
			.element(screen.getByRole('status'))
			.toHaveTextContent(
				'3 datasets and 12 models (412 GB) are deleted with this project. Move anything you want to keep to Workspace first, from its Datasets and Models tabs.'
			);
		expect(asked).toEqual(['/api/projects/acme/my%20run/storage']);
		const models = screen.getByRole('link', { name: 'Models' });
		expect(models.element().getAttribute('href')).toBe('/acme/my run/models');
	});

	it('lists what goes with the project on a second screen before deleting', async () => {
		viewing('member');
		answering({
			datasets: 1,
			models: 1,
			bytes: 3072,
			items: [
				{ kind: 'dataset', path: 'eval/mmlu', bytes: 1024 },
				{ kind: 'model', path: 'my-model', bytes: 2048 }
			]
		});
		render(DeleteProjectDialog, {
			open: true,
			entity: 'acme',
			project: project('bert', 'private')
		});
		await expect.element(screen.getByRole('status')).toBeVisible();
		const next = screen.getByRole('button', { name: 'Continue' });
		await expect.element(next).toBeDisabled();
		await screen.getByRole('textbox').fill('bert');
		await next.click();
		const list = screen.getByRole('list', { name: 'Datasets and models deleted with the project' });
		await expect.element(list).toHaveTextContent('eval/mmlu');
		await expect.element(list).toHaveTextContent('my-model');
		await expect
			.element(screen.getByRole('button', { name: 'Delete project and 2 items' }))
			.toBeEnabled();
		await screen.getByRole('button', { name: 'Back' }).click();
		await expect.element(screen.getByRole('textbox')).toHaveValue('bert');
		// Enter in the name field moves on to the list too, rather than deleting.
		await screen.getByRole('textbox').click();
		await userEvent.keyboard('{Enter}');
		await expect
			.element(screen.getByRole('list', { name: 'Datasets and models deleted with the project' }))
			.toBeVisible();
	});

	it('says one model in the singular, and nothing when there is none', async () => {
		viewing('member');
		answering({ datasets: 0, models: 1, bytes: 2048 });
		const { unmount } = render(DeleteProjectDialog, {
			open: true,
			entity: 'acme',
			project: project('bert', 'private')
		});
		await expect
			.element(screen.getByRole('status'))
			.toHaveTextContent(/^1 model \(2\.0 KB\) is deleted with this project\..* its Models tab\.$/);
		unmount();
		answering({ datasets: 0, models: 0, bytes: 0 });
		render(DeleteProjectDialog, {
			open: true,
			entity: 'acme',
			project: project('bert', 'private')
		});
		await expect.element(screen.getByText('Deletes its 3 runs', { exact: false })).toBeVisible();
		expect(screen.getByRole('status').query()).toBeNull();
	});
});

describe('the runs table from outside the org', () => {
	const table = (access: 'member' | 'public') => {
		viewing(access);
		page.params = { entity: 'acme', project: 'bert' };
		render(WorkspaceHarness, {
			props: { data: workspace(), component: RunsTable, props: { mode: 'table', nameW: 280 } }
		});
	};

	it('offers no selection and no run actions', async () => {
		table('public');
		await expect.element(screen.getByRole('link', { name: 'warm-sun-1' })).toBeVisible();
		await expect.element(screen.getByRole('checkbox')).not.toBeInTheDocument();
		await expect
			.element(screen.getByRole('button', { name: 'Actions for warm-sun-1' }))
			.not.toBeInTheDocument();
	});

	it('offers both to members', async () => {
		table('member');
		await expect.element(screen.getByRole('checkbox', { name: 'Select warm-sun-1' })).toBeVisible();
		await expect
			.element(screen.getByRole('button', { name: 'Actions for warm-sun-1' }))
			.toBeInTheDocument();
	});
});
