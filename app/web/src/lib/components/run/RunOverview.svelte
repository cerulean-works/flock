<script lang="ts">
	import {
		Avatar,
		Button,
		Chip,
		CopyButton,
		Icon,
		Properties,
		Property,
		StateMark,
		hint
	} from '@cerulean-works/ui';
	import { tick } from 'svelte';
	import BarSearch from '#lib/components/BarSearch.svelte';
	import { flatten } from '#lib/data/run.ts';
	import { t } from '#lib/i18n/index.ts';
	import type { RunDetail, RunModels } from '#lib/types.ts';
	import RunModelsList from './RunModels.svelte';
	import {
		dateTime,
		duration,
		formatValue,
		gpus,
		hours,
		money,
		relativeTime,
		stateLabel
	} from '#lib/utils.ts';

	interface Props {
		run: RunDetail;
		/** Its state, as the live stream reports it. */
		runState: string;
		owner: { name: string; avatar_url: string | null } | null;
		/** The org's, for the run's cost; null outside the org, where there's no cost (D113). */
		currency: string | null;
		/** The model versions it made and scored; null when they can't be read. */
		models?: RunModels | null;
		now: number;
		/** Opens the Logs tab, where a failed run's error is. */
		onlogs?: () => void;
	}

	let { run, runState, owner, currency, models = null, now, onlogs }: Props = $props();

	const failed = $derived(runState === 'failed' || runState === 'crashed');

	const config = $derived(flatten(run.config).sort(([a], [b]) => a.localeCompare(b)));
	// wandb's bookkeeping (`_step`, `_runtime`, ...) is in the details already.
	const summary = $derived(
		flatten(run.summary)
			.filter(([k]) => !k.startsWith('_'))
			.sort(([a], [b]) => a.localeCompare(b))
	);

	/** Full precision on hover, where the list rounds. */
	const exact = (v: unknown) =>
		typeof v === 'number' ? String(v) : typeof v === 'string' ? v : formatValue(v);

	const gpu = $derived(gpus(run.gpu_type, run.gpu_count));
	/** The GPUs were corrected by hand (Edit run), rather than detected by wandb. */
	const gpuSetByHand = $derived(
		run.gpu_type !== run.gpu_detected.type || run.gpu_count !== run.gpu_detected.count
	);

	/** A group that is a folding list, not Property rows: set apart by Properties' own rule. */
	const GROUP = 'mt-2 border-t border-divider pt-2';

	// Each list's search: an icon on its row that opens a field in the title's place.
	type ListId = 'config' | 'summary';
	const queries = $state<Record<ListId, string | null>>({ config: null, summary: null });
	/** Each list's name, its keys as the search names them, and the search itself. */
	const LISTS: Record<ListId, { title: string; keys: string; search: string }> = {
		config: {
			title: t('run.config'),
			keys: t('run.configKeys'),
			search: t('run.searchConfig')
		},
		summary: {
			title: t('run.summary'),
			keys: t('run.summaryKeys'),
			search: t('run.searchSummary')
		}
	};
	const match = (rows: [string, unknown][], q: string | null) => {
		const t = q?.trim().toLowerCase();
		return t ? rows.filter(([k]) => k.toLowerCase().includes(t)) : rows;
	};

	/** Closed, the focus goes back to the icon that opened it. */
	async function closeSearch(id: ListId) {
		queries[id] = null;
		await tick();
		document.querySelector<HTMLElement>(`button[aria-label="${LISTS[id].search}"]`)?.focus();
	}

	async function openSearch(id: ListId, details: HTMLDetailsElement | null) {
		queries[id] = '';
		if (details) details.open = true;
		await tick();
		document.querySelector<HTMLInputElement>(`#find-${id} input`)?.focus();
	}
</script>

<!-- Copy on hover, at the row's end. -->
{#snippet copy(text: string, label: string)}
	<CopyButton
		{text}
		{label}
		size="icon-xs"
		class="-my-1 flex-none opacity-0 group-hover/prop:opacity-100 focus-visible:opacity-100 pointer-coarse:opacity-100"
	/>
{/snippet}

{#snippet list(id: ListId, all: [string, unknown][])}
	{@const { title, keys, search } = LISTS[id]}
	{@const q = queries[id]}
	{@const rows = match(all, q)}
	{#if all.length}
		<section class={GROUP} aria-label={title}>
			<details class="group/list" open>
				<summary
					class="-mx-2 flex h-8 cursor-pointer list-none items-center gap-1.5 rounded-md px-2 text-body select-none hover:bg-muted/60 [&::-webkit-details-marker]:hidden"
				>
					<Icon
						name="chevron-right"
						size="sm"
						class="text-muted-foreground group-open/list:rotate-90"
					/>
					<span class="font-medium">{title}</span>
					<span class="text-muted-foreground tabular-nums">{all.length}</span>
					{#if q == null}
						<Button
							variant="quiet"
							size="icon-xs"
							icon="search"
							class="-mr-1 ml-auto"
							aria-label={search}
							{@attach hint(search)}
							onclick={(e) => {
								e.preventDefault();
								void openSearch(id, e.currentTarget.closest('details'));
							}}
						/>
					{/if}
				</summary>
				<!-- Under the list's name, which stays: what's searched and how many keys it holds. -->
				{#if q != null}
					<div class="pt-1" id="find-{id}">
						<BarSearch
							bind:value={() => queries[id] ?? '', (v) => (queries[id] = v)}
							things={keys}
							open
							slash={false}
							onclose={() => closeSearch(id)}
						>
							{#snippet trailing()}
								<span class="flex-none pr-1.5 text-small text-muted-foreground tabular-nums"
									>{rows.length}</span
								>
							{/snippet}
						</BarSearch>
					</div>
				{/if}
				<!-- Keys take what the longest needs, up to a little over half; values the rest. -->
				<dl
					class="grid grid-cols-[fit-content(55%)_minmax(0,1fr)] gap-x-3 pt-1 pb-1 font-mono text-small leading-6"
				>
					{#each rows as [key, value] (key)}
						{@const shown = formatValue(value)}
						<!-- Copy on hover over the value's end (the full value): the value keeps the room. -->
						<div
							class="group/prop col-span-2 -mx-2 grid grid-cols-subgrid rounded-sm px-2 hover:bg-muted"
						>
							<!-- Cut at the start: keys share their prefixes, so the end is what tells them apart. -->
							<dt class="truncate text-left text-muted-foreground" dir="rtl" {@attach hint(key)}>
								<span dir="ltr">{key}</span>
							</dt>
							<dd class="relative flex min-w-0 items-center justify-end">
								<span
									class={['truncate tabular-nums', shown === '–' && 'text-faint']}
									{@attach hint(exact(value))}>{shown}</span
								>
								{#if shown !== '–'}
									<span
										class="absolute inset-y-0 right-0 flex items-center bg-muted pl-1 opacity-0 group-hover/prop:opacity-100 focus-within:opacity-100 pointer-coarse:opacity-100"
									>
										{@render copy(exact(value), t('run.copyValue', { key }))}
									</span>
								{/if}
							</dd>
						</div>
					{:else}
						<p class="col-span-2 py-1 font-sans text-body text-muted-foreground">
							{t('run.noKeys')}
						</p>
					{/each}
				</dl>
			</details>
		</section>
	{/if}
{/snippet}

<!-- The run's state first: a failed one leads with its exit code and the way to its error. -->
<Properties label={t('common.run')}>
	<Property label={t('run.state')}>
		<span class="flex flex-wrap items-baseline gap-x-2">
			<span class="flex items-baseline gap-1.5">
				<StateMark state={runState} label={stateLabel(runState)} />
				{#if run.exitcode != null && run.exitcode !== 0}
					<span class="text-muted-foreground">· {t('run.exitCode', { code: run.exitcode })}</span>
				{/if}
			</span>
			{#if failed && onlogs}
				<Button variant="link" class="font-normal" onclick={onlogs}>{t('run.seeLogs')}</Button>
			{/if}
		</span>
	</Property>
	{#if run.notes}
		<Property label={t('run.notes')} stack>
			<p class="whitespace-pre-line">{run.notes}</p>
		</Property>
	{/if}
	{#if run.description}
		<Property label={t('common.description')} stack>
			<p class="whitespace-pre-line text-muted-foreground">{run.description}</p>
		</Property>
	{/if}
</Properties>

<Properties label={t('run.details')}>
	<Property label={t('run.id')} mono class="group/prop">
		<span class="flex min-w-0 items-center gap-1">
			<span class="run-id truncate">{run.id}</span>
			{@render copy(run.id, t('run.copyId'))}
		</span>
	</Property>
	<Property label={t('run.started')}>
		<span {@attach hint(relativeTime(run.created_at, now))}>{dateTime(run.created_at)}</span>
	</Property>
	{#if run.runtime}<Property label={t('run.runtime')}>{duration(run.runtime)}</Property>{/if}
	<Property label={t('run.loggedBy')}>
		{#if owner}
			<!-- On the name's baseline, as every row: the avatar centres itself beside it. -->
			<span class="flex min-w-0 items-baseline gap-2">
				<Avatar name={owner.name} src={owner.avatar_url} size="xs" decorative class="self-center" />
				<span class="truncate">{owner.name}</span>
			</span>
		{:else}
			<span class="text-faint">–</span>
		{/if}
	</Property>
	{#if gpu}
		<Property label={t('run.gpus')}>
			{gpu}
			{#if gpuSetByHand}<span class="text-muted-foreground">· {t('run.setByHand')}</span>{/if}
		</Property>
	{/if}
	{#if run.gpu_hours}
		<Property label={t('run.gpuHours')}>
			{hours(run.gpu_hours)}{#if currency && run.cost != null}<span class="text-muted-foreground"
					>· {money(run.cost, currency)}</span
				>{/if}
		</Property>
	{/if}
	{#if run.host}<Property label={t('run.host')}>{run.host}</Property>{/if}
	{#if run.group}<Property label={t('common.group')}>{run.group}</Property>{/if}
	{#if run.job_type}<Property label={t('run.jobType')}>{run.job_type}</Property>{/if}
	{#if run.sweep}<Property label={t('run.sweep')}>{run.sweep}</Property>{/if}
	{#if run.tags.length}
		<Property label={run.tags.length === 1 ? t('run.tag') : t('common.tags')}>
			<ul class="flex flex-wrap gap-1" aria-label={t('common.tags')}>
				{#each run.tags as tag (tag)}
					<li class="flex min-w-0"><Chip label={tag} dot /></li>
				{/each}
			</ul>
		</Property>
	{/if}
	{#if run.program}
		<Property label={t('run.command')} mono class="group/prop">
			<span class="flex min-w-0 items-center gap-1">
				<!-- One line, as every other property; the whole command is in the hint and the copy. -->
				<span class="min-w-0 truncate" {@attach hint(run.program)}>{run.program}</span>
				{@render copy(run.program, t('run.copyCommand'))}
			</span>
		</Property>
	{/if}
	{#if run.commit}
		<Property label={t('run.commit')} mono class="group/prop">
			<span class="flex min-w-0 items-center gap-1">
				<span class="truncate" {@attach hint(run.commit)}>{run.commit.slice(0, 12)}</span>
				{@render copy(run.commit, t('run.copyCommit'))}
			</span>
		</Property>
	{/if}
</Properties>

{#if models?.made.length}
	<div class={GROUP}>
		<RunModelsList title={t('run.checkpoints')} versions={models.made} />
	</div>
{/if}
<!-- An API from before 025 answers no `scored`. -->
{#if models?.scored?.length}
	<div class={GROUP}>
		<RunModelsList title={t('run.modelsScored')} versions={models.scored} />
	</div>
{/if}

{@render list('config', config)}
{@render list('summary', summary)}
