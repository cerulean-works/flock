<script lang="ts">
	import { Button, toast } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import Message from '#lib/components/Message.svelte';
	import { datasetsHref } from '#lib/datasets.ts';
	import { endedText, importsAt, progressText } from '#lib/hf.ts';
	import type { HFImportList } from '#lib/hf.svelte.ts';
	import { versionHref } from '#lib/models.ts';
	import type { Scope } from '#lib/scope.ts';
	import type { HFImport } from '#lib/types.ts';
	import CodeSample from '../CodeSample.svelte';

	// The org's Hugging Face imports into this folder, or into its models, each as a row above
	// the listing: progress and Cancel while it runs, then how it ended.
	interface Props {
		/** The scope shown: only its imports show (D159). */
		scope: Scope;
		list: HFImportList;
		kind: 'dataset' | 'model';
		/** The folder shown, for datasets. */
		folder?: string;
	}

	let { scope, list, kind, folder = '' }: Props = $props();

	const rows = $derived(importsAt(list.shown, kind, folder, scope.project));
	let cancelling = $state<number | null>(null);

	async function cancel(job: HFImport) {
		cancelling = job.id;
		try {
			await list.cancel(job.id);
		} catch (e) {
			toast.error((e as Error).message);
		} finally {
			cancelling = null;
		}
	}

	function resultHref(job: HFImport) {
		if (job.kind === 'model' && job.result?.version)
			return versionHref(scope, job.dest, job.result.version);
		const made = job.result?.datasets ?? [];
		return datasetsHref(scope, made.length === 1 ? made[0].path : job.dest);
	}
</script>

{#if rows.length}
	<ul class="mb-5 grid gap-2" aria-label={t('imports.rows')}>
		{#each rows as job (job.id)}
			<li class="bg-card px-3 py-2.5 text-body">
				{#if job.state === 'running'}
					<div class="flex items-center gap-3">
						<div class="min-w-0 flex-1">
							<p class="truncate">
								<Message text={t('imports.importingInto', { repo: job.repo, dest: job.dest })}>
									{#snippet code(inner)}<span class="font-mono text-small">{inner}</span>{/snippet}
								</Message>
							</p>
							<p class="mt-0.5 text-small text-muted-foreground tabular-nums">
								{progressText(job)}
							</p>
						</div>
						<Button
							variant="outline"
							size="sm"
							onclick={() => cancel(job)}
							pending={cancelling === job.id}
						>
							{t('common.cancel')}
						</Button>
					</div>
					<div
						class="mt-2 h-1.5 overflow-hidden rounded-full bg-muted"
						role="progressbar"
						aria-label={t('imports.progressOf', { repo: job.repo })}
						aria-valuemin={0}
						aria-valuemax={100}
						aria-valuenow={Math.round(job.progress * 100)}
					>
						<div
							class="h-full rounded-full bg-primary transition-[width]"
							style:width="{Math.max(2, job.progress * 100)}%"
						></div>
					</div>
				{:else}
					<div class="flex items-start gap-3">
						<div class="grid min-w-0 flex-1 gap-1.5">
							<!-- One line as tall as the Hide button, so they sit centered on each other. -->
							<p class="leading-7">
								{endedText(job)}
								{#if job.state === 'finished'}
									<a class="text-link underline-offset-3 hover:underline" href={resultHref(job)}
										>{t('common.open')}</a
									>
								{/if}
							</p>
							{#if job.state === 'failed'}
								{#if job.error}<p class="text-destructive">{job.error}</p>{/if}
								<CodeSample lang="bash" code={job.command} />
							{/if}
						</div>
						<Button
							variant="ghost"
							size="icon"
							class="size-7"
							aria-label={t('common.hide')}
							onclick={() => list.hide(job.id)}
							icon="x"
						/>
					</div>
				{/if}
			</li>
		{/each}
	</ul>
{/if}
