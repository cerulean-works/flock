<script lang="ts">
	import {
		Button,
		CopyButton,
		Dialog,
		FormError,
		Input,
		Label,
		Textarea
	} from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import { untrack } from 'svelte';
	import { enhance } from '$app/forms';
	import { Mutation, refusal } from '#lib/data/mutation.svelte.ts';
	import { gpus } from '#lib/utils.ts';
	import { getWorkspace } from '#lib/workspace/workspace.svelte.ts';

	interface Props {
		/**
		 * The run's GPUs, to correct them: those in effect and those wandb detected (set by hand
		 * where they differ). Without them the dialog leaves GPUs alone.
		 */
		gpu?: {
			type: string | null;
			count: number | null;
			detected: { type: string | null; count: number | null };
		};
	}

	let { gpu }: Props = $props();

	const ws = getWorkspace();

	// Closes here first; `ws.dialog` is cleared once the closing animation is over, so the
	// dialog keeps its content while it fades.
	let open = $derived(ws.dialog?.kind === 'edit');
	const mutation = new Mutation({
		runs: true,
		success: () => t('runs.saved'),
		done: () => (open = false)
	});

	const text = (v: unknown) => (v == null ? '' : String(v));

	// The run's values when the dialog opened. Untracked, so live updates to the table don't
	// overwrite what is being typed.
	const run = $derived.by(() => {
		const d = ws.dialog;
		if (d?.kind !== 'edit') return null;
		return untrack(() => {
			const row = ws.rowsOf(d.ids)[0];
			if (row === undefined) return null;
			return {
				id: d.ids[0],
				name: ws.nameOf(row),
				group: text(ws.cell(row, 'group')),
				jobType: text(ws.cell(row, 'job_type')),
				notes: text(ws.cell(row, 'notes'))
			};
		});
	});
</script>

<Dialog.Root
	bind:open
	onOpenChangeComplete={(o) => {
		if (o) return;
		ws.dialog = null;
		mutation.reset();
	}}
>
	<Dialog.Content class="sm:max-w-lg">
		{#if run}
			<Dialog.Header>
				<div class="flex items-center gap-1">
					<Dialog.Title>{t('runs.edit')}</Dialog.Title>
					<CopyButton text={run.id} label={t('runs.copyId')} size="icon-xs" />
				</div>
			</Dialog.Header>
			<form method="POST" action="?/edit" class="grid gap-4" use:enhance={mutation.enhance}>
				<input type="hidden" name="run" value={run.id} />
				<div class="grid gap-2">
					<Label for="run-name">{t('common.name')}</Label>
					<Input
						id="run-name"
						name="display_name"
						value={run.name}
						placeholder={run.id}
						autocomplete="off"
					/>
				</div>
				<div class="grid grid-cols-2 gap-3">
					<div class="grid gap-2">
						<Label for="run-group">{t('common.group')}</Label>
						<Input id="run-group" name="group" value={run.group} autocomplete="off" />
					</div>
					<div class="grid gap-2">
						<Label for="run-job-type">{t('runs.columnJobType')}</Label>
						<Input id="run-job-type" name="job_type" value={run.jobType} autocomplete="off" />
					</div>
				</div>
				{#if gpu}
					{@const detected = gpus(gpu.detected.type, gpu.detected.count)}
					<div class="grid grid-cols-[minmax(0,1fr)_7rem] gap-3">
						<div class="grid gap-2">
							<Label for="run-gpu-type">{t('runs.gpuType')}</Label>
							<Input
								id="run-gpu-type"
								name="gpu_type"
								value={gpu.type !== gpu.detected.type ? (gpu.type ?? '') : ''}
								placeholder={gpu.detected.type ?? t('runs.gpuTypeExample')}
								autocomplete="off"
							/>
						</div>
						<div class="grid gap-2">
							<Label for="run-gpu-count">{t('runs.gpuCount')}</Label>
							<Input
								id="run-gpu-count"
								name="gpu_count"
								type="number"
								min="0"
								step="1"
								value={gpu.count !== gpu.detected.count ? (gpu.count ?? '') : ''}
								placeholder={gpu.detected.count == null ? '' : String(gpu.detected.count)}
							/>
						</div>
					</div>
					<p class="-mt-2 text-small text-muted-foreground">
						{t('runs.gpuNote', { detected })}
					</p>
				{/if}
				<div class="grid gap-2">
					<Label for="run-notes">{t('runs.columnNotes')}</Label>
					<Textarea id="run-notes" name="notes" value={run.notes} rows={3} />
				</div>
				<FormError error={refusal(mutation.error, mutation.ids)} />
				<Dialog.Footer>
					<Dialog.Close>{t('common.cancel')}</Dialog.Close>
					<Button variant="primary" type="submit" pending={mutation.pending}
						>{t('common.save')}</Button
					>
				</Dialog.Footer>
			</form>
		{/if}
	</Dialog.Content>
</Dialog.Root>
