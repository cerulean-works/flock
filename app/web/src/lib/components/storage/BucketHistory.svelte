<script lang="ts">
	import { Sheet } from '@cerulean-works/ui';
	import Message from '#lib/components/Message.svelte';
	import { t } from '#lib/i18n/index.ts';
	import { eventVia } from '#lib/s3.ts';
	import { bucketApi } from '#lib/storage.ts';
	import type { BucketDetail } from '#lib/types.ts';
	import { dateTime } from '#lib/utils.ts';
	import Skeleton from '#lib/components/Skeleton.svelte';

	interface Props {
		open: boolean;
		org: string;
		/** The bucket whose history to show; read when the sheet opens. */
		bucket: string;
	}

	let { open = $bindable(), org, bucket }: Props = $props();

	const EVENTS = {
		created: 'storage.eventCreated',
		deleted: 'storage.eventDeleted',
		purged: 'storage.eventPurged'
	} as const;

	let detail = $state<BucketDetail | null>(null);
	let error = $state<string | null>(null);

	$effect(() => {
		if (!open || !bucket) return;
		const controller = new AbortController();
		detail = null;
		error = null;
		fetch(bucketApi(org, bucket, ''), { signal: controller.signal })
			.then(async (res) => {
				const json = await res.json();
				if (!res.ok)
					throw new Error(json.message ?? t('models.flockAnswered', { status: res.status }));
				detail = json as BucketDetail;
			})
			.catch((e: Error) => {
				if (!controller.signal.aborted) error = e.message;
			});
		return () => controller.abort();
	});
</script>

<Sheet.Root bind:open>
	<Sheet.Content side="right" class="gap-0 p-0 sm:max-w-md">
		<Sheet.Header class="border-b border-divider px-5 py-4">
			<Sheet.Title class="font-mono text-large font-normal">{bucket}</Sheet.Title>
			<Sheet.Description>{t('storage.historyBody')}</Sheet.Description>
		</Sheet.Header>
		<div class="overflow-y-auto px-5 py-4 text-body">
			{#if error}
				<p class="text-destructive">{error}</p>
			{:else if !detail}
				<Skeleton shape="lines" />
			{:else}
				<p class="text-muted-foreground">
					<Message text={t('storage.upstreamName', { name: detail.upstream_name })}>
						{#snippet name(inner)}<span class="font-mono text-small">{inner}</span>{/snippet}
					</Message>
				</p>
				<ol class="mt-3 grid gap-2">
					{#each detail.events as event, i (i)}
						<li>
							<p>
								{t(EVENTS[event.kind], { user: event.user?.name ?? null })}
								<span class="text-muted-foreground">{eventVia(event.detail)}</span>
							</p>
							<p class="text-muted-foreground tabular-nums">{dateTime(event.at)}</p>
						</li>
					{/each}
				</ol>
			{/if}
		</div>
	</Sheet.Content>
</Sheet.Root>
