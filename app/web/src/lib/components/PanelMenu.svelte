<script lang="ts">
	import { DropdownMenu, hint } from '@cerulean-works/ui';
	import Settings2Icon from '@lucide/svelte/icons/settings-2';
	import { pins } from '#lib/home/pins.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import { getWorkspace } from '#lib/workspace/workspace.svelte.ts';

	interface Props {
		panel: number;
		onpng: () => void;
		oncsv: () => void;
		/** Hide the log-scale toggle where the panel already shows one. */
		logToggle?: boolean;
	}

	let { panel, onpng, oncsv, logToggle = true }: Props = $props();

	const ws = getWorkspace();

	// On a run's own page (a workspace of one), a logged curve can go to Home (H10): the panel's
	// first metric, for this run.
	const pin = $derived.by(() => {
		const p = ws.panels[panel];
		const run = ws.page.runs.length === 1 ? ws.page.runs[0] : null;
		const metric = p && p.stream === 'history' ? ws.meta.metrics[p.metrics[0]]?.key : undefined;
		if (!run || !metric || ws.page.projectTotal !== 1) return null;
		return {
			org: ws.meta.entity,
			project: ws.meta.project,
			run: run.id,
			label: run.name,
			metric
		};
	});
	const pinned = $derived(pin ? pins.has(pin) : false);
</script>

<DropdownMenu.Root>
	<DropdownMenu.Trigger
		variant="ghost"
		size="icon-sm"
		aria-label={t('charts.panelSettings')}
		{@attach hint(t('charts.panelSettings'))}
	>
		<Settings2Icon size={14} strokeWidth={1.75} />
	</DropdownMenu.Trigger>
	<DropdownMenu.Content align="end" class="w-56">
		<DropdownMenu.Group>
			<DropdownMenu.GroupHeading class="truncate"
				>{ws.panels[panel].title}</DropdownMenu.GroupHeading
			>
			<DropdownMenu.Item onSelect={() => ws.editPanel(panel)} icon="pencil">
				{t('charts.editPanelMore')}
			</DropdownMenu.Item>
			{#if logToggle}
				<DropdownMenu.CheckboxItem
					checked={ws.isLog(panel)}
					onCheckedChange={() => ws.toggleLog(panel)}
				>
					{t('charts.logScaleY')}
				</DropdownMenu.CheckboxItem>
			{/if}
			<DropdownMenu.Item
				disabled={ws.zoomOf(panel) == null}
				onSelect={() => ws.setZoom(panel, null)}
			>
				{t('charts.resetZoom')}
			</DropdownMenu.Item>
		</DropdownMenu.Group>
		{#if pin}
			{@const p = pin}
			<DropdownMenu.Separator />
			<DropdownMenu.Item onSelect={() => pins.toggle(p)} icon={pinned ? 'pin-off' : 'pin'}>
				{t(pinned ? 'charts.unpinFromHome' : 'charts.pinToHome')}
			</DropdownMenu.Item>
		{/if}
		<DropdownMenu.Separator />
		<DropdownMenu.Group>
			<DropdownMenu.Item onSelect={onpng} icon="download"
				>{t('charts.downloadPng')}</DropdownMenu.Item
			>
			<DropdownMenu.Item onSelect={oncsv} icon="download"
				>{t('charts.downloadCsv')}</DropdownMenu.Item
			>
		</DropdownMenu.Group>
		{#if ws.isCustom(panel)}
			<DropdownMenu.Separator />
			<DropdownMenu.Item variant="destructive" onSelect={() => ws.deletePanel(panel)} icon="trash">
				{t('charts.deletePanel')}
			</DropdownMenu.Item>
		{/if}
	</DropdownMenu.Content>
</DropdownMenu.Root>
