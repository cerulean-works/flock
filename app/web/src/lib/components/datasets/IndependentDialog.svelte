<script lang="ts">
	import { AlertDialog, Button, FormError, toast } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import { invalidateAll } from '$app/navigation';
	import { DatasetError, datasetCall, datasetRef, datasetsApi } from '#lib/datasets.ts';
	import type { Scope } from '#lib/scope.ts';
	import type { DatasetJob } from '#lib/types.ts';
	import { bytes } from '#lib/utils.ts';
	import ConfirmField from '../ConfirmField.svelte';
	import CodeSample from '../CodeSample.svelte';

	// Making a fork or blend independent (D178): a full copy, and its history goes.
	interface Props {
		open: boolean;
		scope: Scope;
		path: string;
		/** Its data size now, which is roughly what gets copied. */
		size: number | null;
	}

	let { open = $bindable(), scope, path, size }: Props = $props();

	let typed = $state('');
	let error = $state<string | null>(null);
	let command = $state<string | null>(null);
	let pending = $state(false);
	let job = $state<DatasetJob | null>(null);

	async function start() {
		pending = true;
		error = null;
		command = null;
		try {
			job = await datasetCall<DatasetJob>(datasetsApi(scope.org, 'independent'), {
				method: 'POST',
				body: { path: datasetRef(scope, path) }
			});
			while (job.state === 'running') {
				await new Promise((r) => setTimeout(r, 1000));
				job = await datasetCall<DatasetJob>(datasetsApi(scope.org, `jobs/${job.id}`));
			}
			if (job.state !== 'finished')
				throw new Error(job.error ?? t('datasets.independentEnded', { state: job.state }));
			toast.success(t('datasets.independentNow', { path }));
			open = false;
			await invalidateAll();
		} catch (e) {
			error = (e as Error).message;
			if (e instanceof DatasetError && typeof e.body.command === 'string') command = e.body.command;
		} finally {
			pending = false;
		}
	}
</script>

<AlertDialog.Root
	bind:open={() => open, (o) => (open = pending ? true : o)}
	onOpenChangeComplete={(o) => {
		if (o) return;
		typed = '';
		error = null;
		command = null;
		job = null;
	}}
>
	<AlertDialog.Content class="sm:max-w-md">
		<AlertDialog.Header>
			<AlertDialog.Title>{t('datasets.independentAsk', { path })}</AlertDialog.Title>
			<AlertDialog.Description>
				{t('datasets.independentHint', { size: size === null ? null : bytes(size) })}
			</AlertDialog.Description>
		</AlertDialog.Header>
		<form
			class="grid gap-4"
			onsubmit={(e) => {
				e.preventDefault();
				if (typed === path) void start();
			}}
		>
			<ConfirmField id="independent-path" text={path} bind:value={typed} disabled={pending} />
			{#if pending && job}
				<p class="text-body text-muted-foreground tabular-nums">
					{t('datasets.copying', { pct: Math.round(job.progress * 100) })}
				</p>
			{/if}
			<FormError {error} />
			{#if command}<CodeSample code={command} lang="bash" />{/if}
			<AlertDialog.Footer>
				<AlertDialog.Cancel disabled={pending}>{t('common.cancel')}</AlertDialog.Cancel>
				<Button variant="primary" type="submit" disabled={typed !== path || pending} {pending}>
					{t('datasets.makeIndependent')}
				</Button>
			</AlertDialog.Footer>
		</form>
	</AlertDialog.Content>
</AlertDialog.Root>
