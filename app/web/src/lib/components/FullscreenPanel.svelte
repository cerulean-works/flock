<script lang="ts">
	import { Button, Chip, Dialog, Label, Separator, Switch, hint } from '@cerulean-works/ui';
	import type { ResolvedPathname } from '$app/types';
	import { downloadCsv, downloadPng } from '#lib/chart/export.ts';
	import { t } from '#lib/i18n/index.ts';
	import { getWorkspace } from '#lib/workspace/workspace.svelte.ts';
	import { panelElement } from '#lib/comments.ts';
	import { getComments } from '#lib/comments.svelte.ts';
	import CommentAnchor from './comments/CommentAnchor.svelte';
	import CommentsButton from './comments/CommentsButton.svelte';
	import CommentsPanel from './comments/CommentsPanel.svelte';
	import LinePlot from './LinePlot.svelte';
	import PanelLegend from './PanelLegend.svelte';
	import PanelMenu from './PanelMenu.svelte';
	import RunEye from './RunEye.svelte';

	interface Props {
		panel: number;
		closeHref: ResolvedPathname;
		prevHref: ResolvedPathname | null;
		nextHref: ResolvedPathname | null;
		onclose: (e?: MouseEvent) => void;
	}

	let { panel, closeHref, prevHref, nextHref, onclose }: Props = $props();

	const ws = getWorkspace();
	const view = $derived(ws.panels[panel]);

	const element = $derived(panelElement(view.id));
	const comments = getComments();

	let plot = $state<LinePlot>();
</script>

<!-- Rendered in place rather than portalled, so a full-screen deep link is server-rendered. -->
<Dialog.Root open onOpenChange={(open) => !open && onclose()}>
	<Dialog.Content
		portalProps={{ disabled: true }}
		showCloseButton={false}
		class="fullscreen fixed inset-0 top-0 left-0 flex max-h-none w-full max-w-none translate-0 flex-col gap-0 rounded-none bg-background p-0 ring-0 sm:max-w-none"
	>
		<header class="flex items-end gap-4 border-b border-divider px-7 pt-5 pb-4">
			<div class="group/card flex min-w-0 flex-1 items-center gap-2">
				<Dialog.Title class="truncate text-display font-normal">
					{view.title}
				</Dialog.Title>
				{#if element}<CommentAnchor {element} where={view.title} />{/if}
			</div>
			<div class="flex items-center gap-1.5">
				{#if ws.zoomOf(panel) != null}
					<Button variant="outline" onclick={() => ws.setZoom(panel, null)}
						>{t('charts.resetZoom')}</Button
					>
				{/if}
				<div class="flex items-center gap-2 px-2">
					<Switch
						id="fullscreen-log"
						checked={ws.isLog(panel)}
						onCheckedChange={() => ws.toggleLog(panel)}
					/>
					<Label for="fullscreen-log">{t('charts.logScale')}</Label>
				</div>
				<Button variant="outline" onclick={() => ws.editPanel(panel)} icon="pencil">
					{t('charts.editPanel')}
				</Button>
				<PanelMenu
					{panel}
					logToggle={false}
					onpng={() => downloadPng(plot?.snapshot() ?? null, view.title)}
					oncsv={() => downloadCsv(ws, panel)}
				/>
				<CommentsButton />
				<Separator orientation="vertical" class="mx-1.5 h-5! data-vertical:self-center" />
				<Button
					variant="ghost"
					size="icon-sm"
					href={prevHref ?? closeHref}
					disabled={!prevHref}
					class="aria-disabled:pointer-events-none aria-disabled:opacity-40"
					aria-label={t('charts.previousPanel')}
					{@attach hint(t('charts.previousPanelKey'))}
					data-sveltekit-replacestate
					icon="chevron-left"
				/>
				<Button
					variant="ghost"
					size="icon-sm"
					href={nextHref ?? closeHref}
					disabled={!nextHref}
					class="aria-disabled:pointer-events-none aria-disabled:opacity-40"
					aria-label={t('charts.nextPanel')}
					{@attach hint(t('charts.nextPanelKey'))}
					data-sveltekit-replacestate
					icon="chevron-right"
				/>
				<Button
					variant="ghost"
					size="icon-sm"
					href={closeHref}
					onclick={onclose}
					aria-label={t('charts.closeFullScreen')}
					{@attach hint(t('charts.closeKey'))}
					icon="x"
				/>
			</div>
		</header>
		<div class="flex min-h-0 flex-1">
			<div class="flex min-w-0 flex-1 flex-col pt-6 pr-6 pb-3 pl-3">
				<PanelLegend {view} metricsOnly class="mb-3 ml-16 text-body" />
				<div class="min-h-0 flex-1">
					<LinePlot bind:this={plot} {panel} surface="fullscreen" active={true} />
				</div>
				<p class="mt-2.5 ml-16 text-small text-faint">
					{t(comments?.active && element ? 'charts.fullScreenComment' : 'charts.fullScreenHelp')}
				</p>
			</div>
			<!-- As wide as a run's overview, its text on the same 16px inset as its heading. Open
			     comments take its place, as they do the properties'. -->
			{#if comments?.active}
				<CommentsPanel />
			{:else}
				<aside
					class="flex w-[22rem] flex-none flex-col border-l border-divider"
					aria-label={t('common.runs')}
				>
					<p class="px-4 pt-3.5 pb-2.5 text-body text-muted-foreground">
						{t('charts.runsPlotted', { shown: ws.visible.length, total: ws.page.runs.length })}
					</p>
					<ul class="flex-1 overflow-y-auto px-2 pb-4">
						{#each ws.page.runs as run, row (run.id)}
							{@const shown = !ws.hidden.has(run.id)}
							<li
								class={[
									'flex h-[30px] items-center gap-2 rounded-md px-2 text-body',
									ws.focus === row && 'bg-accent'
								]}
								onpointerenter={() => (ws.hover = row)}
								onpointerleave={() => (ws.hover = null)}
							>
								<RunEye
									color={ws.colors[row]}
									{shown}
									label={t(shown ? 'charts.hideRun' : 'charts.showRun', { name: run.name })}
									onclick={() => ws.toggleRun(row)}
								/>
								<Button
									variant="link"
									class={[
										'min-w-0 flex-1 justify-start font-normal hover:no-underline',
										shown ? 'text-foreground' : 'text-faint'
									]}
									onclick={() => ws.togglePin(row)}
									{@attach hint(run.name)}
								>
									<span class="truncate">{run.name}</span>
								</Button>
								{#if ws.pinned === row}
									<Chip label={t('charts.pinned')} />
								{/if}
							</li>
						{/each}
					</ul>
				</aside>
			{/if}
		</div>
	</Dialog.Content>
</Dialog.Root>
