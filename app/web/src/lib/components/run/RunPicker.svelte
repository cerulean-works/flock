<script lang="ts">
	import { hint } from '#lib/hint.svelte.ts';
	import ArrowLeftIcon from '@lucide/svelte/icons/arrow-left';
	import CheckIcon from '@lucide/svelte/icons/check';
	import ChevronDownIcon from '@lucide/svelte/icons/chevron-down';
	import FolderIcon from '@lucide/svelte/icons/folder';
	import XIcon from '@lucide/svelte/icons/x';
	import { tick, type Snippet } from 'svelte';
	import * as Popover from '#lib/components/ui/popover/index.js';
	import type { ProjectInfo, RunChoice } from '#lib/types.ts';
	import { relativeTime } from '#lib/utils.ts';
	import Skeleton from '#lib/components/Skeleton.svelte';
	import MenuSearch from '#lib/components/MenuSearch.svelte';

	/**
	 * Picks one side of a comparison (025 D185) from the keyboard: the search box has focus, ↑↓
	 * move, Enter picks. It lists the runs of one project, the side's own at first, and from three
	 * letters on the org's other projects' matches too, in one ranked list. Backspace in an empty
	 * box (or the project chip) lists the org's projects to browse one.
	 */
	interface Props {
		/** `A` or `B`, on the trigger and in labels. */
		side: string;
		/** The run on this side now. `project` empty: the org's runs, from every project. */
		entity: string;
		project: string;
		run: string;
		/** Opened from outside too, by the page's A and B shortcuts. */
		open?: boolean;
		onpick: (entity: string, project: string, run: string) => void;
		/** The other side's run, `entity/project/id`: left out, a run isn't compared with itself. */
		exclude?: string;
		/** The field's content: the run on this side, which the whole field opens the list from. */
		children?: Snippet;
		/** In place of the field, another trigger (a button), given the trigger's props. */
		trigger?: Snippet<[Record<string, unknown>]>;
		/**
		 * Runs ticked in the list, in place of the run on this side: a picker that stays open
		 * (`stay`) to tick several, as Add runs… does on the leaderboard.
		 */
		ticked?: (choice: RunChoice) => boolean;
		/** Stays open after a pick. */
		stay?: boolean;
		/** The list's label in place of `Search runs for {side}`. */
		label?: string;
	}

	let {
		side,
		entity,
		project,
		run,
		open = $bindable(false),
		onpick,
		exclude,
		children,
		trigger,
		ticked,
		stay = false,
		label
	}: Props = $props();

	const id = $props.id();
	let mode = $state<'runs' | 'projects'>('runs');
	// The project listed, which the chip shows: the side's own until another is chosen.
	let chosen = $state<{ entity: string; project: string } | null>(null);
	const scope = $derived(chosen ?? { entity, project });
	let query = $state('');
	let active = $state(0);
	let runs = $state<RunChoice[] | null>(null);
	let projects = $state<ProjectInfo[] | null>(null);
	let failed = $state<string | null>(null);

	// Each opening starts over, however it was opened (a click, or the page's shortcut).
	$effect(() => {
		if (open) return;
		mode = 'runs';
		chosen = null;
		query = '';
		failed = null;
	});

	// The runs of the project listed, searched as typed (and the org's, past two letters).
	$effect(() => {
		if (!open || mode !== 'runs') return;
		const { entity: e, project: p } = scope;
		const q = query.trim();
		const controller = new AbortController();
		const timer = setTimeout(
			async () => {
				try {
					// No project: Flock's search over the whole org (D257).
					const res = await fetch(
						p
							? `/api/projects/${encodeURIComponent(e)}/${encodeURIComponent(p)}/run-choices?${new URLSearchParams({ q })}`
							: `/api/orgs/${encodeURIComponent(e)}/run-choices?${new URLSearchParams({ q })}`,
						{ signal: controller.signal }
					);
					if (!res.ok)
						throw new Error(`Couldn’t list the runs of ${p ? `${e}/${p}` : e} (${res.status})`);
					const got = ((await res.json()) as { runs: RunChoice[] }).runs;
					runs = got.filter((c) => `${c.entity}/${c.project}/${c.id}` !== exclude);
					failed = null;
					// Unsearched, the list starts on the run this side shows.
					const at = q
						? -1
						: runs.findIndex((c) => c.id === run && c.entity === entity && c.project === project);
					active = Math.max(0, at);
				} catch (err) {
					if (!controller.signal.aborted) failed = (err as Error).message;
				}
			},
			q ? 150 : 0
		);
		return () => {
			clearTimeout(timer);
			controller.abort();
		};
	});

	// The org's projects with runs, read once, the first time they're listed.
	$effect(() => {
		if (!open || mode !== 'projects' || projects) return;
		const controller = new AbortController();
		const { signal } = controller;
		fetch(`/api/projects?${new URLSearchParams({ entity })}`, { signal })
			.then((res) => res.json() as Promise<{ projects: ProjectInfo[] }>)
			.then((got) => {
				projects = got.projects.filter((p) => p.run_count > 0);
				active = Math.max(
					0,
					projects.findIndex((p) => p.name === scope.project)
				);
			})
			.catch((err: Error) => {
				if (!signal.aborted) failed = err.message;
			});
		return () => controller.abort();
	});

	const shownProjects = $derived(
		(projects ?? []).filter((p) => p.name.toLowerCase().includes(query.trim().toLowerCase()))
	);
	const count = $derived(mode === 'runs' ? (runs?.length ?? 0) : shownProjects.length);
	const now = Date.now() / 1000;

	let field = $state<HTMLInputElement | null>(null);
	/** Typing always goes to the search field, whichever list shows. */
	const refocus = () => void tick().then(() => field?.focus());

	function toProjects() {
		refocus();
		mode = 'projects';
		query = '';
		active = Math.max(
			0,
			(projects ?? []).findIndex((p) => p.name === scope.project)
		);
	}

	function toRuns(p: ProjectInfo) {
		chosen = { entity: p.entity, project: p.name };
		refocus();
		mode = 'runs';
		query = '';
		runs = null;
	}

	function pick(choice: RunChoice) {
		if (!stay) open = false;
		onpick(choice.entity, choice.project, choice.id);
	}

	function onkeydown(e: KeyboardEvent) {
		if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
			e.preventDefault();
			if (count) active = (active + (e.key === 'ArrowDown' ? 1 : count - 1)) % count;
		} else if (e.key === 'Enter') {
			e.preventDefault();
			if (mode === 'runs' && runs?.[active]) pick(runs[active]);
			else if (mode === 'projects' && shownProjects[active]) toRuns(shownProjects[active]);
		} else if (e.key === 'Backspace' && !e.repeat && !query && mode === 'runs') {
			e.preventDefault();
			toProjects();
		}
	}

	// The active option stays in view as the arrows move it.
	$effect(() => {
		void active;
		document.getElementById(`${id}-${mode}-${active}`)?.scrollIntoView({ block: 'nearest' });
	});

	/** `flock:flock/olmo-1b@3` as `olmo-1b@3`. */
	const shortModel = (m: string | null) =>
		m
			?.replace(/^flock:/, '')
			.split('/')
			.pop() ?? '';
</script>

<Popover.Root bind:open>
	<Popover.Trigger>
		{#snippet child({ props })}
			{#if trigger}
				{@render trigger(props)}
			{:else}
				<!-- A quiet control in the view bar: the side's letter, the run, a caret. -->
				<button
					{...props}
					type="button"
					{@attach hint(`Change run ${side}  ${side}`)}
					class="group/field flex h-7 max-w-full min-w-0 items-center gap-1.5 rounded-md px-2 text-left text-[13px] text-subtle transition-colors outline-none hover:bg-muted hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50 data-[state=open]:bg-muted data-[state=open]:text-foreground"
				>
					<span class="flex-none text-muted-foreground">{side}</span>
					<span class="min-w-0 truncate">{@render children?.()}</span>
					<ChevronDownIcon
						class="size-3.5 flex-none text-muted-foreground transition-transform group-data-[state=open]/field:rotate-180"
					/>
				</button>
			{/if}
		{/snippet}
	</Popover.Trigger>
	<Popover.Content
		align="start"
		collisionPadding={16}
		class="w-[28rem] max-w-[calc(100vw-2rem)] gap-0 p-0"
		onOpenAutoFocus={(e) => {
			e.preventDefault();
			field?.focus();
		}}
	>
		<MenuSearch
			bind:ref={field}
			role="combobox"
			aria-expanded="true"
			aria-controls="{id}-list"
			aria-activedescendant={count ? `${id}-${mode}-${active}` : undefined}
			label={mode === 'runs' ? (label ?? `Search runs for ${side}`) : 'Search projects'}
			placeholder={mode === 'runs' ? 'Search runs…' : 'Search projects…'}
			bind:value={query}
			oninput={() => (active = 0)}
			{onkeydown}
			onback={mode === 'projects'
				? () => {
						// Back to the runs, rather than closing.
						mode = 'runs';
						query = '';
					}
				: undefined}
		>
			{#snippet before()}
				{#if mode === 'runs'}
					<button
						type="button"
						class="inline-flex max-w-40 flex-none items-center gap-1 rounded bg-secondary px-1.5 py-0.5 text-xs hover:bg-accent"
						{@attach hint(
							scope.project
								? `Runs of ${scope.entity}/${scope.project}: click, or Backspace, to change project`
								: 'Runs of every project: click, or Backspace, to pick one'
						)}
						onclick={toProjects}
					>
						<FolderIcon class="size-3 flex-none text-muted-foreground" />
						<span class="truncate">{scope.project || 'All projects'}</span>
						{#if scope.project}<XIcon class="size-3 flex-none text-muted-foreground" />{/if}
					</button>
				{:else}
					<button
						type="button"
						class="flex-none rounded p-0.5 text-muted-foreground hover:bg-accent"
						aria-label="Back to the runs"
						onclick={() => {
							mode = 'runs';
							refocus();
						}}
					>
						<ArrowLeftIcon class="size-3.5" />
					</button>
				{/if}
			{/snippet}
		</MenuSearch>
		<div id="{id}-list" role="listbox" class="max-h-72 overflow-y-auto p-1 text-[13px]">
			{#if failed}
				<p class="px-2 py-2 text-xs text-destructive" role="alert">{failed}</p>
			{:else if mode === 'runs'}
				{#if runs === null}
					<Skeleton shape="lines" class="px-2" />
				{/if}
				{#each runs ?? [] as r, i (`${r.entity}/${r.project}/${r.id}`)}
					{@const current = ticked
						? ticked(r)
						: r.entity === entity && r.project === project && r.id === run}
					{@const away = r.entity !== scope.entity || r.project !== scope.project}
					<!-- svelte-ignore a11y_click_events_have_key_events -->
					<div
						id="{id}-runs-{i}"
						role="option"
						tabindex="-1"
						aria-selected={i === active}
						class="flex cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 aria-selected:bg-accent"
						onmousemove={() => (active = i)}
						onclick={() => pick(r)}
					>
						<CheckIcon class={['size-3.5 flex-none', !current && 'invisible']} />
						<!-- Three columns: the name takes the room, the model and the age one width each, so
						     every row's model starts at one x. -->
						<!-- Another project's run carries its project, faint, after the name. -->
						<span class="flex min-w-0 flex-1 items-baseline gap-1.5">
							<span class="min-w-0 truncate">{r.display_name ?? r.id}</span>
							{#if away}<span class="flex-none truncate text-xs text-faint">{r.project}</span>{/if}
						</span>
						<span
							class="w-32 flex-none truncate text-muted-foreground max-sm:hidden"
							{@attach hint(r.model ?? undefined)}>{shortModel(r.model)}</span
						>
						<span class="w-14 flex-none text-right text-xs text-faint"
							>{relativeTime(r.created_at, now)}</span
						>
					</div>
				{:else}
					{#if runs}
						<p class="px-2 py-2 text-xs text-muted-foreground">
							No runs {query.trim() ? 'match' : scope.project ? 'in this project' : 'yet'}.
						</p>
					{/if}
				{/each}
			{:else}
				{#if projects === null}
					<Skeleton shape="lines" class="px-2" />
				{/if}
				{#each shownProjects as p, i (p.name)}
					<!-- svelte-ignore a11y_click_events_have_key_events -->
					<div
						id="{id}-projects-{i}"
						role="option"
						tabindex="-1"
						aria-selected={i === active}
						class="flex cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 aria-selected:bg-accent"
						onmousemove={() => (active = i)}
						onclick={() => toRuns(p)}
					>
						<FolderIcon class="size-3.5 flex-none text-muted-foreground" />
						<span class="min-w-0 flex-1 truncate">{p.name}</span>
						{#if p.name === scope.project}<CheckIcon class="size-3.5 flex-none" />{/if}
					</div>
				{:else}
					{#if projects}
						<p class="px-2 py-2 text-xs text-muted-foreground">
							{query.trim() ? 'No projects match.' : 'No projects have runs.'}
						</p>
					{/if}
				{/each}
			{/if}
		</div>
	</Popover.Content>
</Popover.Root>
