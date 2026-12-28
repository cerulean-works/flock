<script lang="ts">
	import { CopyBlock, CopyButton, Dialog } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import Message from '#lib/components/Message.svelte';
	import { accountHref } from '#lib/settings.ts';
	import { datasetUri, pyString, readSnippet } from '#lib/datasets.ts';
	import type { Scope } from '#lib/scope.ts';
	import type { S3Config } from '#lib/types.ts';

	interface Props {
		open: boolean;
		scope: Scope;
		/** Relative to the scope. */
		path: string;
		/** Where it really is in flock-datasets (under `-projects/` in a project, D160). */
		objectKey?: string;
		/** The S3 proxy clients connect to. */
		s3: S3Config;
	}

	let { open = $bindable(), scope, path, objectKey = path, s3 }: Props = $props();

	const uri = $derived(datasetUri(objectKey));
	// A project's dataset is found by name, so code never holds its project's number (D160).
	const locate = $derived(
		scope.project === null
			? null
			: [
					'import lance',
					'from flock.hub import datasets',
					'',
					`where = datasets.location(${pyString(path)}, project=${pyString(scope.project)})`,
					'ds = lance.dataset(where.uri, storage_options=where.storage_options)'
				].join('\n')
	);
</script>

<!-- Where the dataset lives in S3, and how to open it with Lance from outside Flock. -->
<Dialog.Root bind:open>
	<Dialog.Content class="sm:max-w-xl">
		<Dialog.Header>
			<Dialog.Title>{t('datasets.accessInS3')}</Dialog.Title>
		</Dialog.Header>
		<dl class="grid min-w-0 grid-cols-[auto_minmax(0,1fr)] items-center gap-x-4 gap-y-1 text-body">
			<dt class="text-muted-foreground">{t('datasets.s3Uri')}</dt>
			<dd class="flex min-w-0 items-center gap-1">
				<span class="truncate font-mono text-small">{uri}</span>
				<CopyButton text={uri} label={t('datasets.copyS3Uri')} />
			</dd>
			<dt class="text-muted-foreground">{t('datasets.endpoint')}</dt>
			<dd class="flex min-w-0 items-center gap-1">
				<span class="truncate font-mono text-small">{s3.endpoint}</span>
				<CopyButton text={s3.endpoint} label={t('datasets.copyEndpoint')} />
			</dd>
		</dl>
		<div class="grid min-w-0 gap-1.5">
			<p class="text-body text-muted-foreground">Python</p>
			<CopyBlock text={locate ?? readSnippet(path, s3.endpoint, s3.region, uri)} />
		</div>
		<p class="text-body text-muted-foreground">
			<Message text={t('datasets.createS3Keys')}>
				{#snippet link(inner)}<a
						class="text-link underline-offset-3 hover:underline"
						href={accountHref('keys', { keys: 's3' })}>{inner}</a
					>{/snippet}
			</Message>
		</p>
	</Dialog.Content>
</Dialog.Root>
