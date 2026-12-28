<script lang="ts">
	import { Button, Chip, Properties, Property } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import type { Scope } from '#lib/scope.ts';
	import { refHref } from '#lib/datasets.ts';
	import type { DatasetInfo } from '#lib/types.ts';
	import { bytes, dateTime } from '#lib/utils.ts';

	interface Props {
		scope: Scope;
		/** The version shown. */
		info: DatasetInfo;
		/** The tags on that version. */
		tags: string[];
		/** For a blend made by Flock: opens the blend dialog filled in with its settings. */
		onblendagain?: () => void;
		/** For a fork or blend that still reads its sources (D178). */
		onindependent?: () => void;
	}

	let { scope, info, tags, onblendagain, onindependent }: Props = $props();

	const origin = $derived(info.origin ?? null);
	const fmt = (n: number) => n.toLocaleString('en-US');
	/** How much of a source a blend took: a percentage, or a multiple once oversampled. */
	const share = (rows: number, live: number) =>
		!live
			? ''
			: rows > live
				? t('datasets.timesItsRows', { times: (rows / live).toFixed(1) })
				: t('datasets.percentOfItsRows', {
						percent: ((rows / live) * 100).toFixed(rows / live < 0.1 ? 2 : 1)
					});
	const sourceFacts = (s: { fraction?: number; version: number; rows: number; live: number }) =>
		[
			s.fraction === undefined ? '' : `${Math.round(s.fraction * 1000) / 10}%`,
			`v${s.version}`,
			t('datasets.nRows', { n: s.rows }),
			share(s.rows, s.live)
		]
			.filter(Boolean)
			.join(' · ');
	const LINK = 'text-link underline-offset-3 hover:underline';
</script>

<!-- The version's facts in the page's properties pane (D6): its numbers, where it came from, and
     what reads it. -->
<Properties label={t('datasets.versionN', { version: info.version })}>
	<Property label={t('datasets.rows')}>{fmt(info.rows)}</Property>
	<Property label={t('common.columns')}>{fmt(info.columns)}</Property>
	<Property label={t('datasets.fragments')}>{fmt(info.fragments)}</Property>
	<Property label={t('datasets.dataSize')}>{bytes(info.data_size)}</Property>
	<Property label={t('datasets.written')}>{dateTime(info.timestamp)}</Property>
	{#if tags.length}
		<Property label={tags.length === 1 ? t('datasets.tag') : t('common.tags')}>
			<ul class="flex flex-wrap gap-1" aria-label={t('common.tags')}>
				{#each tags as tag (tag)}
					<li class="flex min-w-0"><Chip label={tag} dot /></li>
				{/each}
			</ul>
		</Property>
	{/if}
</Properties>

{#if origin}
	<Properties label={origin.kind === 'fork' ? t('datasets.fork') : t('datasets.blend')}>
		{#if origin.kind === 'fork'}
			<Property label={t('datasets.forkedFrom')}>
				<a
					class={['font-mono text-small break-all', LINK]}
					href={refHref(scope.org, origin.source.path, origin.source.version)}
					>{origin.source.path}</a
				>
				<span class="text-muted-foreground">v{origin.source.version}</span>
			</Property>
		{:else}
			<Property label={t('datasets.seed')}>{origin.seed}</Property>
			<Property label={t('datasets.split')}>
				{origin.spec.mode === 'fraction'
					? t('datasets.byPercentage', { total: origin.spec.total })
					: t('datasets.byRowCount')}
			</Property>
			{#if origin.replace}<Property label={t('datasets.oversampled')}>{t('datasets.yes')}</Property
				>{/if}
			<Property label={t('datasets.sources')} stack>
				<ul class="grid gap-2" aria-label={t('datasets.sources')}>
					{#each origin.sources as s (s.path)}
						<li>
							<a
								class={['font-mono text-small break-all', LINK]}
								href={refHref(scope.org, s.path, s.version)}>{s.path}</a
							>
							<p class="text-small text-muted-foreground tabular-nums">{sourceFacts(s)}</p>
						</li>
					{/each}
				</ul>
			</Property>
		{/if}
		{#if origin.independent}
			<p class="py-1.5 text-body text-muted-foreground">{t('datasets.ownCopy')}</p>
		{/if}
		{#if (onblendagain && origin.kind === 'blend') || (onindependent && !origin.independent)}
			<div class="flex flex-wrap gap-x-3 gap-y-1 py-1.5 text-body">
				{#if onblendagain && origin.kind === 'blend'}
					<Button variant="link" class="font-normal" onclick={onblendagain}
						>{t('datasets.blendAgain')}</Button
					>
				{/if}
				{#if onindependent && !origin.independent}
					<Button variant="link" class="font-normal" onclick={onindependent}>
						{t('datasets.makeIndependentMore')}
					</Button>
				{/if}
			</div>
		{/if}
	</Properties>
{/if}

{#if info.dependents?.count}
	{@const d = info.dependents}
	<Properties label={t('datasets.dependents')}>
		<Property label={t('datasets.readBy')} stack>
			<ul class="grid gap-1" aria-label={t('datasets.dependents')}>
				{#each d.paths as p (p)}
					<li>
						<a class={['font-mono text-small break-all', LINK]} href={refHref(scope.org, p)}>{p}</a>
					</li>
				{/each}
				{#if d.trashed}
					<li class="text-muted-foreground">{t('datasets.inTrash', { n: d.trashed })}</li>
				{/if}
				{#if d.count - d.trashed > d.paths.length}
					<li class="text-muted-foreground">
						{t('datasets.andMore', { n: d.count - d.trashed - d.paths.length })}
					</li>
				{/if}
			</ul>
		</Property>
		<p class="py-1.5 text-small text-muted-foreground">
			{t('datasets.heldInPlace')}
		</p>
	</Properties>
{/if}
