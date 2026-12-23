<script lang="ts">
	import { Button, Icon, hint } from '@cerulean-works/ui';
	import type { ResolvedPathname } from '$app/types';
	import { downloadCsv, downloadPng } from '#lib/chart/export.ts';
	import { t } from '#lib/i18n/index.ts';
	import { sectionLabel } from '#lib/workspace/layout.ts';
	import { getWorkspace, MAX_PLOT_H, MIN_PLOT_H } from '#lib/workspace/workspace.svelte.ts';
	import { panelElement } from '#lib/comments.ts';
	import CommentAnchor from './comments/CommentAnchor.svelte';
	import LinePlot from './LinePlot.svelte';
	import PanelLegend from './PanelLegend.svelte';
	import PanelMenu from './PanelMenu.svelte';

	interface Props {
		panel: number;
		active: boolean;
		root: HTMLElement | null;
		onpaint?: () => void;
		fullscreenHref: ResolvedPathname;
		onfullscreen: (e: MouseEvent) => void;
		/** Picked up to be moved (pointer down on the header); the grid does the moving. */
		ongrab: (e: PointerEvent) => void;
		/** Moved one place earlier or later from the keyboard. */
		onnudge: (by: -1 | 1) => void;
		/** Being dragged: lifted above the others. */
		dragging?: boolean;
	}

	let {
		panel,
		active,
		root,
		onpaint,
		fullscreenHref,
		onfullscreen,
		ongrab,
		onnudge,
		dragging = false
	}: Props = $props();

	const ws = getWorkspace();
	const view = $derived(ws.panels[panel]);
	const element = $derived(panelElement(view.id));
	const section = $derived(view.section);

	const zoomed = $derived(ws.zoomOf(panel) != null);
	const pinned = $derived(ws.isPinned(panel));
	// Panels of a section share one height, so its rows stay even.
	const height = $derived(ws.heightOf(section));

	let plot = $state<LinePlot>();
	let resizing = $state(false);

	/** Drag the bottom edge: every panel of the section follows. */
	function startResize(e: PointerEvent) {
		if (e.button !== 0) return;
		e.preventDefault();
		const el = e.currentTarget as HTMLElement;
		el.setPointerCapture(e.pointerId);
		const y0 = e.clientY;
		const h0 = height;
		const sec = section;
		resizing = true;
		ws.cursor = null;
		const move = (ev: PointerEvent) => ws.setHeight(sec, h0 + ev.clientY - y0, false);
		const up = (ev: PointerEvent) => {
			ws.setHeight(sec, h0 + ev.clientY - y0);
			resizing = false;
			el.removeEventListener('pointermove', move);
			el.removeEventListener('pointerup', up);
			el.removeEventListener('pointercancel', up);
		};
		el.addEventListener('pointermove', move);
		el.addEventListener('pointerup', up);
		el.addEventListener('pointercancel', up);
	}

	function resizeKey(e: KeyboardEvent) {
		const by = { ArrowUp: -16, ArrowDown: 16 }[e.key];
		if (by == null) return;
		e.preventDefault();
		ws.setHeight(section, height + by);
	}

	function gripKey(e: KeyboardEvent) {
		const by = ({ ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 } as const)[
			e.key as 'ArrowLeft'
		];
		if (by == null) return;
		e.preventDefault();
		onnudge(by);
	}
</script>

<div
	class={[
		'card group/card relative flex min-w-0 flex-col gap-1.5 overflow-hidden bg-card pt-3 pb-2',
		dragging && 'shadow-popover ring-1 ring-foreground/15'
	]}
	role="group"
	aria-label={view.title}
>
	<!-- The header is the handle; its buttons keep their clicks. -->
	<!-- svelte-ignore a11y_no_static_element_interactions -->
	<div
		class={[
			'grid min-h-7 grid-cols-[1fr_auto] items-center gap-1 px-3',
			dragging ? 'cursor-grabbing' : 'cursor-grab'
		]}
		onpointerdown={ongrab}
	>
		<div class="flex min-w-0 items-center text-body font-medium" {@attach hint(view.title)}>
			<button
				class={[
					'-ml-1.5 grid h-6 w-4 flex-none cursor-[inherit] place-items-center rounded-xs text-faint transition-opacity hover:text-muted-foreground focus-visible:opacity-100',
					dragging ? 'opacity-100' : 'opacity-0 group-hover/card:opacity-100'
				]}
				data-grip
				aria-label={t('charts.movePanel', { title: view.title })}
				{@attach hint(t('charts.dragToMove'))}
				onkeydown={gripKey}
			>
				<Icon name="grip-vertical" size="sm" />
			</button>
			<span class="min-w-0 truncate">
				<span class="font-normal text-muted-foreground">{view.title.slice(0, view.prefix)}</span
				>{view.title.slice(view.prefix)}
			</span>
			{#if active && element}<CommentAnchor {element} where={view.title} />{/if}
			{#if pinned}
				<Icon
					name="pin"
					size="xs"
					class="ml-1.5 flex-none text-muted-foreground"
					aria-label={t('charts.pinned')}
				/>
			{/if}
		</div>
		<div
			class={[
				'flex cursor-default items-center gap-0.5 justify-self-end',
				'group-focus-within/card:opacity-100 group-hover/card:opacity-100 has-aria-expanded:opacity-100',
				zoomed ? 'opacity-100' : 'opacity-0'
			]}
		>
			{#if zoomed}
				<Button variant="link" size="xs" onclick={() => ws.setZoom(panel, null)}
					>{t('charts.resetZoom')}</Button
				>
			{/if}
			<Button
				variant="ghost"
				size="icon-sm"
				onclick={() => ws.togglePinned(panel)}
				{@attach hint(t(pinned ? 'charts.unpin' : 'charts.pinToFront'))}
				aria-label={t(pinned ? 'charts.unpinPanel' : 'charts.pinPanel', { title: view.title })}
				aria-pressed={pinned}
			>
				{#if pinned}<Icon name="pin-off" />{:else}<Icon name="pin" />{/if}
			</Button>
			<Button
				variant="ghost"
				size="icon-sm"
				href={fullscreenHref}
				onclick={onfullscreen}
				{@attach hint(t('charts.fullScreen'))}
				aria-label={t('charts.panelFullScreen', { title: view.title })}
				icon="maximize-2"
			/>
			<PanelMenu
				{panel}
				onpng={() => downloadPng(plot?.snapshot() ?? null, view.title)}
				oncsv={() => downloadCsv(ws, panel)}
			/>
		</div>
	</div>
	<div class="flex flex-col gap-1.5 pr-3 pl-1.5">
		<PanelLegend {view} />
		<div style:height="{height}px">
			<LinePlot bind:this={plot} {panel} surface="grid" {active} {root} {onpaint} />
		</div>
	</div>
	<!-- Resizes the section's panels; double-click goes back to the default height. A focusable
	     separator is ARIA's window splitter: arrow keys resize too. -->
	<!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
	<div
		class={[
			'group/resize absolute inset-x-0 bottom-0 z-1 grid h-2.5 cursor-row-resize touch-none place-items-center outline-none',
			'after:h-[3px] after:w-10 after:rounded-full after:transition-colors focus-visible:after:bg-ring',
			resizing ? 'after:bg-ring' : 'after:bg-transparent hover:after:bg-border'
		]}
		role="separator"
		aria-orientation="horizontal"
		aria-label={t('charts.resizePanels', { section: sectionLabel(section) })}
		aria-valuenow={height}
		aria-valuemin={MIN_PLOT_H}
		aria-valuemax={MAX_PLOT_H}
		tabindex="0"
		{@attach hint(t('charts.dragToResize'))}
		onpointerdown={startResize}
		ondblclick={() => ws.setHeight(section, null)}
		onkeydown={resizeKey}
	></div>
</div>
