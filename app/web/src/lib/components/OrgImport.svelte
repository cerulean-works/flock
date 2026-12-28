<script lang="ts" module>
	import { importShown } from '#lib/wandb.ts';
	import type { OrgImport as Job } from '#lib/types.ts';
</script>

<script lang="ts">
	import { Button, FormError, StateMark, hint, toast } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import Message from '#lib/components/Message.svelte';
	import { enhance } from '$app/forms';
	import { invalidateAll } from '$app/navigation';
	import MetaItem from '#lib/components/MetaItem.svelte';
	import MetaRow from '#lib/components/MetaRow.svelte';
	import WandbImportFields from '#lib/components/WandbImportFields.svelte';
	import { Mutation } from '#lib/data/mutation.svelte.ts';
	import type { ImportState } from '#lib/types.ts';
	import { dateTime, relativeTime } from '#lib/utils.ts';
	import { pollImport, wandbImport } from '#lib/wandb.ts';

	interface Props {
		/** The org's ID: the W&B entity imported when none is entered. */
		org: string;
		/** What people call it. */
		label: string;
		/** The org's latest import, or null if it never had one. Shown only while it matters. */
		job: Job | null;
		/** Only super admins start and cancel imports. */
		superadmin: boolean;
		now: number;
	}

	let { org, label, job, superadmin, now }: Props = $props();

	const running = $derived(job?.state === 'running');
	// The import on show: none once it has finished, been cancelled, or failed a while ago.
	const shown = $derived(importShown(job, now) ? job : null);
	$effect(() => {
		if (running) return pollImport();
	});

	// Polling reloads this page only. When the import moves on to another project, or ends,
	// reload the sidebar too, which lists the org's projects. A finished import leaves the page,
	// so a toast says it finished.
	let seen: string | null = null;
	$effect(() => {
		const mark = job ? `${job.state}/${job.current_project}/${job.projects_done}` : null;
		if (seen !== null && mark !== seen) {
			if (seen.startsWith('running/') && job?.state === 'finished')
				toast.success(t('imports.runsImportedFrom', { n: job.runs_done, entity: job.entity }));
			invalidateAll();
		}
		seen = mark;
	});

	const STATES: Record<ImportState, { label: string; tone: string }> = {
		running: { label: t('imports.stateRunning'), tone: 'bg-state-running' },
		finished: { label: t('imports.stateFinished'), tone: 'bg-state-finished' },
		failed: { label: t('imports.stateFailed'), tone: 'bg-state-failed' },
		cancelled: { label: t('imports.stateCancelled'), tone: 'bg-faint' },
		interrupted: { label: t('imports.stateInterrupted'), tone: 'bg-faint' }
	};

	// Copied and skipped runs are both done with; the total can grow as runs are listed.
	const handled = $derived(shown ? shown.runs_done + shown.runs_skipped + shown.runs_failed : 0);
	const share = $derived(
		shown && shown.runs_total > 0 ? Math.min(1, handled / shown.runs_total) : 0
	);

	let resuming = $state(false);
	const starting = new Mutation({
		validate: (form) => {
			const wandb = wandbImport(form, org);
			return wandb && 'error' in wandb ? wandb.error : null;
		},
		success: () => t('imports.started'),
		done: () => (resuming = false)
	});
	// It may have ended on its own just before the cancel arrived.
	const cancelling = new Mutation<{ import: Job }>({
		toastErrors: true,
		success: (data) =>
			data.import.state === 'cancelled' ? t('imports.cancelled') : t('imports.alreadyEnded')
	});
</script>

{#if shown}
	<div class="mt-4 grid gap-3 rounded-lg border border-divider p-4">
		<div class="flex flex-wrap items-center gap-x-3 gap-y-1">
			<StateMark state={shown.state} label={STATES[shown.state].label} />
			<span class="min-w-0 truncate">
				<Message
					text={shown.base_url === 'https://api.wandb.ai'
						? t('imports.from', { entity: shown.entity })
						: t('imports.fromServer', { entity: shown.entity, server: shown.base_url })}
				>
					{#snippet name(inner)}<span class="font-medium">{inner}</span>{/snippet}
					{#snippet server(inner)}<span class="text-muted-foreground">{inner}</span>{/snippet}
				</Message>
			</span>
			<span
				class="ml-auto text-body text-muted-foreground"
				{@attach hint(dateTime(shown.started_at))}
			>
				{#if shown.finished_at}
					{t('imports.endedAt', { time: relativeTime(shown.finished_at, now) })}
				{:else}
					{t('imports.startedAt', { time: relativeTime(shown.started_at, now) })}
				{/if}
			</span>
		</div>

		<div
			class="h-1.5 overflow-hidden rounded-full bg-muted"
			role="progressbar"
			aria-label={t('imports.runsImported')}
			aria-valuemin={0}
			aria-valuemax={shown.runs_total}
			aria-valuenow={handled}
		>
			<div
				class={['h-full rounded-full transition-[width]', STATES[shown.state].tone]}
				style:width="{share * 100}%"
			></div>
		</div>

		<MetaRow>
			<MetaItem icon="activity" class="text-foreground">
				{t('imports.runsDone', { done: handled, total: shown.runs_total })}
			</MetaItem>
			<MetaItem icon="folder">
				{t('imports.projectsDone', { done: shown.projects_done, total: shown.projects_total })}
			</MetaItem>
			{#if running && shown.current_project}
				<MetaItem icon="folder-input">
					<Message text={t('imports.copying', { project: shown.current_project })}>
						{#snippet name(inner)}<span class="text-foreground">{inner}</span>{/snippet}
					</Message>
				</MetaItem>
			{/if}
			{#if shown.runs_skipped}
				<MetaItem icon="circle-check"
					>{t('imports.alreadyHere', { n: shown.runs_skipped })}</MetaItem
				>
			{/if}
			{#if shown.runs_failed}
				<MetaItem icon="triangle-exclamation-point" class="text-destructive">
					{t('imports.nFailed', { n: shown.runs_failed })}
				</MetaItem>
			{/if}
		</MetaRow>

		{#if shown.error}
			<p class="text-body break-words text-destructive">
				{shown.state === 'failed' ? t('imports.stoppedByError') : t('imports.lastError')}
				{shown.error}
			</p>
		{/if}
		{#if shown.state === 'interrupted'}
			<p class="text-body text-muted-foreground">
				{t('imports.interruptedHint')}
			</p>
		{/if}

		{#if superadmin}
			{#if running}
				<form method="POST" action="?/cancelImport" use:enhance={cancelling.enhance}>
					<Button type="submit" variant="outline" pending={cancelling.pending}>
						{t('imports.cancel')}
					</Button>
				</form>
			{:else if !resuming}
				<div>
					<Button variant="outline" onclick={() => (resuming = true)} icon="download">
						{t('imports.resume')}
					</Button>
				</div>
			{/if}
		{/if}
	</div>
{:else if superadmin && !resuming}
	<p class="mt-2 text-muted-foreground">
		{t('imports.copyEverything', { org: label })}
	</p>
	<div class="mt-4">
		<Button variant="outline" onclick={() => (resuming = true)} icon="download">
			{t('imports.fromWandb')}
		</Button>
	</div>
{/if}

{#if superadmin && resuming && !running}
	<form method="POST" action="?/startImport" class="mt-4 grid gap-4" use:enhance={starting.enhance}>
		<WandbImportFields
			id="org-wandb"
			{org}
			entity={job?.entity ?? ''}
			url={job?.base_url ?? ''}
			always
		/>
		<p class="text-body text-muted-foreground">{t('imports.runsSkipped', { org: label })}</p>
		<FormError error={starting.error} />
		<div class="flex gap-2">
			<Button variant="primary" type="submit" pending={starting.pending}>
				{shown ? t('imports.resume') : t('imports.start')}
			</Button>
			<Button variant="outline" onclick={() => (resuming = false)}>{t('common.cancel')}</Button>
		</div>
	</form>
{/if}
