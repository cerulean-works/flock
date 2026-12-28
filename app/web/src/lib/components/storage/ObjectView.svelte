<script lang="ts">
	import {
		Button,
		CopyButton,
		DropdownMenu,
		Properties,
		Property,
		hint,
		toast
	} from '@cerulean-works/ui';
	import { goto } from '$app/navigation';
	import DetailPage from '#lib/components/DetailPage.svelte';
	import { t } from '#lib/i18n/index.ts';
	import {
		RUNS_BUCKET,
		bucketCall,
		nameOf,
		objectHref,
		parentOf,
		s3Uri,
		type Crumb
	} from '#lib/storage.ts';
	import type { ObjectDetails, Presigned } from '#lib/types.ts';
	import { MODELS_BUCKET } from '#lib/models.ts';
	import { bytes, dateTime } from '#lib/utils.ts';
	import DeleteObjectsDialog from './DeleteObjectsDialog.svelte';
	import ObjectPreview from './ObjectPreview.svelte';

	interface Props {
		org: string;
		bucket: string;
		object: ObjectDetails;
		/** The header's steps before the object's name: Storage › bucket › folders. */
		trail?: Crumb[];
	}

	let { org, bucket, object, trail = [] }: Props = $props();

	const presign = (link = false) =>
		bucketCall<Presigned>(org, bucket, 'presign', { method: 'get', key: object.key, link });

	async function download() {
		try {
			window.location.assign((await presign()).url!);
		} catch (e) {
			toast.error((e as Error).message);
		}
	}

	async function copyLink() {
		try {
			const { url } = await presign(true);
			await navigator.clipboard.writeText(url!);
			toast.success(t('storage.linkCopied'));
		} catch (e) {
			toast.error((e as Error).message);
		}
	}

	let deleting = $state(false);

	const meta = $derived(Object.entries(object.metadata));
	const uri = $derived(s3Uri(bucket, object.key));
</script>

{#snippet controls()}
	<Button
		variant="quiet"
		size="icon-bar"
		aria-label={t('storage.download')}
		onclick={download}
		icon="download"
	/>
	<Button
		variant="quiet"
		size="icon-bar"
		aria-label={t('storage.copyLink')}
		{@attach hint(t('storage.copyLinkHint'))}
		onclick={copyLink}
		icon="link"
	/>
	{#if bucket !== MODELS_BUCKET && bucket !== RUNS_BUCKET}
		<DropdownMenu.Root>
			<DropdownMenu.Trigger
				variant="quiet"
				size="icon-bar"
				aria-label={t('storage.moreActions')}
				icon="ellipsis"
			/>
			<DropdownMenu.Content align="end" class="w-40">
				<DropdownMenu.Item variant="destructive" onSelect={() => (deleting = true)} icon="trash">
					{t('common.deleteMore')}
				</DropdownMenu.Item>
			</DropdownMenu.Content>
		</DropdownMenu.Root>
	{/if}
{/snippet}

{#snippet properties()}
	<Properties label={t('storage.object')}>
		<Property label="S3 URI" stack>
			<span class="flex items-start gap-1">
				<!-- Wrapping at its slashes, and anywhere only when a part is longer than the line. -->
				<span class="min-w-0 pt-1 font-mono text-small wrap-anywhere"
					>{#each uri.split('/') as part, i (i)}{#if i}/<wbr />{/if}{part}{/each}</span
				>
				<CopyButton text={uri} label={t('storage.copyUri')} />
			</span>
		</Property>
		<Property label={t('common.size')}>
			<span {@attach hint(t('storage.bytes', { n: object.size }))}>{bytes(object.size)}</span>
		</Property>
		{#if object.last_modified !== null}
			<Property label={t('storage.modified')}>{dateTime(object.last_modified)}</Property>
		{/if}
		{#if object.content_type}<Property label={t('common.type')}>{object.content_type}</Property
			>{/if}
		{#if object.etag}
			<Property label="ETag" mono><span class="break-all">{object.etag}</span></Property>
		{/if}
	</Properties>
	{#if meta.length}
		<Properties label={t('storage.metadata')}>
			{#each meta as [key, value] (key)}
				<Property label={key} mono stack><span class="break-all">{value}</span></Property>
			{/each}
		</Properties>
	{/if}
{/snippet}

<DetailPage title={nameOf(object.key)} {trail} {controls} {properties}>
	<ObjectPreview {org} {bucket} {object} ondownload={download} />
</DetailPage>

<DeleteObjectsDialog
	bind:open={deleting}
	{org}
	{bucket}
	keys={[object.key]}
	prefixes={[]}
	ondeleted={() => goto(objectHref(org, bucket, parentOf(object.key)), { invalidateAll: true })}
/>
