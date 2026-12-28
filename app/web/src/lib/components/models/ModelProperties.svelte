<script lang="ts">
	import { Chip, Properties, Property, hint } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import { runPathHref, sortTags } from '#lib/models.ts';
	import type { ModelInfo, ModelVersionDetail } from '#lib/types.ts';
	import { bytes, dateTime } from '#lib/utils.ts';

	interface Props {
		info: ModelInfo;
		/** The version shown. */
		version: ModelVersionDetail;
	}

	let { info, version }: Props = $props();

	const runHref = $derived(version.run ? runPathHref(version.run) : null);
	const madePrimary = $derived(version.primary && info.primary_set_at !== null);
</script>

<!-- The version's facts in the page's properties pane (D6). -->
<Properties label={t('models.versionNumber', { version: version.number })}>
	<Property label={t('common.size')}>{bytes(version.total_bytes)}</Property>
	<Property label={t('common.files')}>{version.files.length.toLocaleString('en-US')}</Property>
	{#if version.step !== null}
		<Property label={t('models.step')}>{version.step.toLocaleString('en-US')}</Property>
	{/if}
	<Property label={t('models.pushed')}>{dateTime(version.created_at)}</Property>
	{#if version.created_by}<Property label={t('models.pushedBy')}>{version.created_by.name}</Property
		>{/if}
	{#if version.tags.length}
		<!-- py-2: a 24px chip keeps the row at the pane's 40px. -->
		<Property label={version.tags.length === 1 ? t('models.tag') : t('common.tags')} class="py-2">
			<!-- A long tag ends in an ellipsis inside the pane; its hint has it whole. -->
			<ul class="flex max-w-full min-w-0 flex-wrap gap-1" aria-label={t('common.tags')}>
				{#each sortTags(version.tags) as tag (tag)}
					<li class="flex max-w-full min-w-0" {@attach hint(tag)}>
						<Chip label={tag} dot class="max-w-full min-w-0" />
					</li>
				{/each}
			</ul>
		</Property>
	{/if}
	<Property label={t('models.digest')} mono>
		<span {@attach hint(version.digest)}>{version.digest.slice(0, 12)}</span>
	</Property>
</Properties>

{#if version.run || madePrimary}
	<Properties label={t('models.lineage')}>
		{#if version.run}
			<Property label={t('common.run')} stack>
				{#if runHref}
					<a class="break-all text-link underline-offset-3 hover:underline" href={runHref}
						>{version.run}</a
					>
				{:else}
					<span class="break-all">{version.run}</span>
				{/if}
			</Property>
		{/if}
		{#if madePrimary && info.primary_set_at !== null}
			<Property label={t('models.madePrimary')}>{dateTime(info.primary_set_at)}</Property>
			{#if info.primary_set_by}
				<Property label={t('models.madePrimaryBy')}>{info.primary_set_by.name}</Property>
			{/if}
		{/if}
	</Properties>
{/if}
