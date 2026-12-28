<script lang="ts">
	import { Label, Popover, Select, Switch, hint } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import { ROWS_MAX } from '#lib/workspace/layout.ts';
	import { getWorkspace } from '#lib/workspace/workspace.svelte.ts';
	import { NO_SMOOTHING, smooths } from '#lib/chart/series.ts';
	import SmoothingPicker from './SmoothingPicker.svelte';
	import XAxisPicker from './XAxisPicker.svelte';

	/** `embedded`: the settings alone, inside the view's settings (ViewSettings). */
	let { embedded = false }: { embedded?: boolean } = $props();

	const ws = getWorkspace();
	let content = $state<HTMLElement | null>(null);
</script>

<!-- X axis, smoothing, outliers and rows of panels for every line plot of the workspace. -->
{#snippet body()}
	<div class="grid gap-2">
		<Label class="w-fit" {@attach hint(t('charts.xAxisHelp'))}>{t('charts.xAxis')}</Label>
		<XAxisPicker value={ws.xAxis} onchange={(v) => (ws.xAxis = v ?? '_step')} />
	</div>
	<SmoothingPicker
		id="ws-smoothing"
		label={t('charts.smoothing')}
		value={ws.smoothing}
		onchange={(v) => (ws.smoothing = v ?? NO_SMOOTHING)}
	/>
	<div class="flex items-center justify-between gap-4">
		<Label for="show-original" class={[!smooths(ws.smoothing) && 'opacity-50']}>
			{t('charts.showOriginal')}
		</Label>
		<Switch id="show-original" bind:checked={ws.showOriginal} disabled={!smooths(ws.smoothing)} />
	</div>
	<div class="flex items-center justify-between gap-4">
		<Label for="forecast">{t('charts.forecast')}</Label>
		<Switch id="forecast" bind:checked={ws.forecast} />
	</div>
	<div class="flex items-center justify-between gap-4">
		<Label for="ignore-outliers">{t('charts.ignoreOutliersScaling')}</Label>
		<Switch id="ignore-outliers" bind:checked={ws.ignoreOutliers} />
	</div>
	<div class="flex items-center justify-between gap-4">
		<Label {@attach hint(t('charts.defaultRowsHelp'))}>
			{t('charts.defaultRows')}
		</Label>
		<Select.Root
			type="single"
			value={String(ws.defaultRows)}
			onValueChange={(v) => (ws.defaultRows = Number(v))}
		>
			<Select.Trigger size="sm" class="w-20" aria-label={t('charts.defaultRows')}>
				{ws.defaultRows === ROWS_MAX ? t('charts.allRows') : ws.defaultRows}
			</Select.Trigger>
			<Select.Content>
				{#each [1, 2, 3, 4, 6, ROWS_MAX] as n (n)}
					<Select.Item value={String(n)}>{n === ROWS_MAX ? t('charts.allRows') : n}</Select.Item>
				{/each}
			</Select.Content>
		</Select.Root>
	</div>
{/snippet}

{#if embedded}
	<div class="grid gap-4 p-4">{@render body()}</div>
{:else}
	<Popover.Root>
		<Popover.Trigger
			variant="quiet"
			size="icon-bar"
			icon="sliders-horizontal"
			aria-label={t('charts.plotSettings')}
			{@attach hint(t('charts.plotSettings'))}
		/>
		<Popover.Content
			bind:ref={content}
			align="end"
			collisionPadding={16}
			class="w-80 gap-4"
			onOpenAutoFocus={(e) => {
				e.preventDefault();
				content?.focus();
			}}
		>
			{@render body()}
		</Popover.Content>
	</Popover.Root>
{/if}
