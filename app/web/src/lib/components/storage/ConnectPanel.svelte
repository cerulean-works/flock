<script lang="ts">
	import { CopyButton } from '@cerulean-works/ui';
	import Message from '#lib/components/Message.svelte';
	import { t } from '#lib/i18n/index.ts';
	import { accountHref } from '#lib/settings.ts';
	import CodeSample from '../CodeSample.svelte';

	interface Props {
		org: string;
		endpoint: string;
		region: string;
		/** A bucket to name in the examples. */
		bucket: string;
	}

	let { org, endpoint, region, bucket }: Props = $props();

	const snippets = $derived([
		{
			label: t('storage.awsCli'),
			lang: 'bash' as const,
			code: `flock s3 configure --org ${org}\naws s3 ls s3://${bucket}/ --profile flock`
		},
		{
			label: t('storage.shellVariables'),
			lang: 'bash' as const,
			code: `eval "$(flock s3 credentials --org ${org})"\naws s3 ls s3://${bucket}/`
		},
		{
			label: 'Python',
			lang: 'python' as const,
			code: [
				'from flock.hub import s3',
				'',
				`creds = s3.credentials("${org}")`,
				'client = creds.boto3_client()',
				`client.list_objects_v2(Bucket="${bucket}")`
			].join('\n')
		}
	]);
</script>

<!--
	How to reach the org's buckets from code: the proxy's address, and ready-to-copy snippets.
	The body of the Storage page's Connect dialog.
-->
<div class="min-w-0">
	<dl class="grid grid-cols-[auto_1fr] items-center gap-x-4 gap-y-1 text-body">
		<dt class="text-muted-foreground">{t('storage.endpoint')}</dt>
		<dd class="flex min-w-0 items-center gap-1">
			<span class="truncate font-mono text-small">{endpoint}</span>
			<CopyButton text={endpoint} label={t('storage.copyEndpoint')} />
		</dd>
		<dt class="text-muted-foreground">{t('storage.region')}</dt>
		<dd class="font-mono text-small">{region}</dd>
	</dl>
	<div class="mt-4 grid gap-3">
		{#each snippets as s (s.label)}
			<div class="grid gap-1.5">
				<p class="text-body text-muted-foreground">{s.label}</p>
				<CodeSample code={s.code} lang={s.lang} />
			</div>
		{/each}
	</div>
	<p class="mt-3 text-body text-muted-foreground">
		<Message text={t('storage.needsKey')}>
			{#snippet code(inner)}<code class="font-mono">{inner}</code>{/snippet}
			{#snippet account(inner)}<a
					class="text-link underline-offset-3 hover:underline"
					href={accountHref('keys', { keys: 's3' })}>{inner}</a
				>{/snippet}
		</Message>
	</p>
</div>
