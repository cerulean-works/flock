<script lang="ts">
	import { Button, ConfirmDialog, Icon, hint } from '@cerulean-works/ui';
	import { tick, untrack } from 'svelte';
	import { SvelteSet } from 'svelte/reactivity';
	import { panelElement } from '#lib/comments.ts';
	import { getComments } from '#lib/comments.svelte.ts';
	import { showPanelCurves, warmPanels } from '#lib/data/page-reads.ts';
	import { t } from '#lib/i18n/index.ts';
	import type { RunPage } from '#lib/types.ts';
	import { flip } from 'svelte/animate';
	import { prefersReducedMotion } from 'svelte/motion';
	import type { ResolvedPathname } from '$app/types';
	import { pageStart, ROWS_MAX, ROWS_MIN, sectionLabel } from '#lib/workspace/layout.ts';
	import { getWorkspace } from '#lib/workspace/workspace.svelte.ts';
	import PanelCard from './PanelCard.svelte';
	import { BAND_H, HEAD_H } from './RunsTable.svelte';

	interface Props {
		shown: boolean;
		/** Mount a run's cards as they approach the scroll pane, in their saved order. */
		deferCards?: boolean;
		/** Prepare the expanded section pages for the project's next view. */
		warm?: boolean;
		/** Plots are live (shown and not covered by a full-screen panel). */
		active: boolean;
		panelHref: (panel: number) => ResolvedPathname;
		onfullscreen: (panel: number, e: MouseEvent) => void;
		/**
		 * Beside the runs table (the workspace), whose header the first section's lines up with,
		 * from `--pane-left` (else the name column's edge); otherwise the pane fills its container
		 * (a run's page).
		 */
		beside?: boolean;
		/** Below the runs table (Visualize stacked), from `--table-h` down, across the page. */
		below?: boolean;
		/** Whether small sections may share a row; not beside the table, which reads by rows. */
		pack?: boolean;
	}

	let {
		shown,
		deferCards = false,
		warm = false,
		active,
		panelHref,
		onfullscreen,
		beside = true,
		below = false,
		pack = true
	}: Props = $props();

	const ws = getWorkspace();
	let root = $state<HTMLDivElement | null>(null);
	let paneHeight = $state(0);
	let paintedPage = $state.raw<RunPage>();

	// A comment opened from the list: its plot comes into view, where its pin then opens it.
	const comments = getComments();
	const commented = $derived(comments?.thread?.anchor.element);
	$effect(() => {
		const id = comments?.open;
		if (typeof id !== 'number' || !commented || !active) return;
		untrack(() => {
			if (comments?.pinned.has(id)) return;
			const panel = ws.panelDefs.findIndex((def) => panelElement(def.id) === commented);
			root?.querySelector(`[data-panel="${panel}"]`)?.scrollIntoView({ block: 'nearest' });
		});
	});

	const mounted = new SvelteSet<string>();

	function reveal(entries: IntersectionObserverEntry[]) {
		for (const { target, isIntersecting } of entries) {
			if (!isIntersecting || !active || !root?.contains(target)) continue;
			const cell = target.parentElement!;
			const panel = Number(cell.dataset.panel);
			if (document.activeElement === target) {
				void tick().then(() =>
					cell.querySelector<HTMLAnchorElement>('a[href]')?.focus({ preventScroll: true })
				);
			}
			const view = ws.panels[panel];
			mounted.add(ws.panelDefs[panel].id);
			showPanelCurves(ws, view, ws.axisOf(view));
		}
	}

	const observer = $derived(
		deferCards && active && root
			? new IntersectionObserver(reveal, { root, rootMargin: '200px 0px' })
			: null
	);

	// Warm the next two screens of logged curves after the first plot paints. Cards still
	// mount at the smaller reveal margin, and folded sections have no cells to observe.
	const prefetch = $derived(
		deferCards && active && root && paneHeight && ws.page.historyPending && paintedPage === ws.page
			? new IntersectionObserver(
					(entries, source) => {
						if (source !== prefetch) return;
						for (const { target, isIntersecting } of entries) {
							if (!isIntersecting || !root?.contains(target)) continue;
							source.unobserve(target);
							const view = ws.panels[Number(target.parentElement!.dataset.panel)];
							if (view.stream === 'history') showPanelCurves(ws, view, ws.axisOf(view));
						}
					},
					{ root, rootMargin: `${paneHeight * 2}px 0px` }
				)
			: null
	);
	function firstPaint() {
		paintedPage = ws.page;
	}
	$effect(() => {
		const current = observer;
		return () => current?.disconnect();
	});
	$effect(() => {
		const current = prefetch;
		return () => current?.disconnect();
	});
	function watchCard(el: HTMLElement) {
		const current = observer;
		const ahead = prefetch;
		current?.observe(el);
		ahead?.observe(el);
		return () => {
			current?.unobserve(el);
			ahead?.unobserve(el);
		};
	}

	/**
	 * Columns of panels the pane fits across: the list's own tracks, the template a full-width
	 * section's grid has, resolved; four until the list is laid out.
	 */
	let columns = $state(4);
	/** Panel columns: up to four, none narrower than 340 px (a pane of 1 to 4 across). */
	const TRACKS =
		'grid-cols-[repeat(auto-fill,minmax(min(100%,max(340px,calc((100%_-_2.25rem)/4))),1fr))]';

	function observeColumns(el: HTMLElement) {
		const measure = () => {
			const tracks = getComputedStyle(el).gridTemplateColumns;
			if (el.offsetWidth && tracks !== 'none') columns = Math.max(1, tracks.split(' ').length);
		};
		const observer = new ResizeObserver(measure);
		observer.observe(el);
		return () => observer.disconnect();
	}

	/** Panels to a page of a section: as many rows as it shows, of as many as the grid fits. */
	const perPage = (key: string) => columns * ws.sectionRows(key);

	$effect(() => {
		if (!warm || !root || !paneHeight) return;
		const panels = ws.sections.flatMap((sec) => {
			if (ws.collapsed.has(sec.key)) return [];
			const per = perPage(sec.key);
			const start = pageStart(ws.sectionStart[sec.key] ?? 0, per, sec.panels.length);
			return sec.panels.slice(start, start + per);
		});
		warmPanels(ws, panels);
	});

	const countOf = (key: string) => ws.sections.find((s) => s.key === key)?.panels.length ?? 0;

	/** Index of the first panel a section's page shows. */
	const firstShown = (key: string) =>
		pageStart(ws.sectionStart[key] ?? 0, perPage(key), countOf(key));

	/** Show the page of a section's panels from `start`, as it will be shown (`pageStart`). */
	const showFrom = (key: string, start: number) =>
		ws.setSectionStart(key, pageStart(start, perPage(key), countOf(key)));

	// ------------------------------------------------------------------------------------------
	// Moving panels and sections. What's dragged follows the pointer while the others make room
	// for it; it lands where it is dropped. The order is then kept for this project.

	/** The panel being dragged, and how far it is from its place in the grid. */
	let drag = $state<{ panel: number; x: number; y: number } | null>(null);
	/** The section being dragged, and how far it is from its place in the list. */
	let sectionDrag = $state<{ key: string; x: number; y: number } | null>(null);
	/** The section whose rows are being resized. */
	let rowsDrag = $state<string | null>(null);
	let list = $state<HTMLDivElement | null>(null);

	const EDGE = 56; // px from the pane's top or bottom where dragging scrolls it

	/**
	 * Follow a drag that a press started. Once the pointer has moved a few px, `begin`; then
	 * `follow` on every move, and while the pane scrolls under a pointer held near its top or
	 * bottom; `end` once, when it's let go. Escape, the window losing focus or the pointer being
	 * taken away `cancel` first. `pointer` is kept current, so `follow` can run again later.
	 *
	 * The pane captures the pointer, not the handle: handles move with what they move, and
	 * moving the element that holds a capture releases it. Moves would then reach the charts
	 * under the pointer, and its release could be missed, leaving the drag hanging. Plots ignore
	 * the pointer while `ws.dragging`.
	 */
	function track(
		e: PointerEvent,
		{
			begin,
			follow,
			end,
			cancel
		}: { begin: () => void; follow: () => void; end: () => void; cancel?: () => void }
	) {
		const pane = root!;
		const id = e.pointerId;
		const start = { x: e.clientX, y: e.clientY };
		const pointer = { ...start };
		let started = false;
		let done = false;
		let frame = 0;

		function scroll() {
			frame = 0;
			if (done) return;
			const r = pane.getBoundingClientRect();
			const by =
				pointer.y < r.top + EDGE
					? -(r.top + EDGE - pointer.y) / 4
					: pointer.y > r.bottom - EDGE
						? (pointer.y - (r.bottom - EDGE)) / 4
						: 0;
			if (!by) return;
			pane.scrollTop += by;
			follow();
			frame = requestAnimationFrame(scroll);
		}

		function finish(cancelled: boolean) {
			if (done) return;
			done = true;
			cancelAnimationFrame(frame);
			window.removeEventListener('pointermove', move, true);
			window.removeEventListener('pointerup', up, true);
			window.removeEventListener('pointercancel', stop, true);
			window.removeEventListener('keydown', key, true);
			window.removeEventListener('blur', stop);
			pane.removeEventListener('lostpointercapture', lost);
			if (!started) return;
			if (pane.hasPointerCapture(id)) pane.releasePointerCapture(id);
			ws.dragging = false;
			if (cancelled) cancel?.();
			end();
		}

		const move = (ev: PointerEvent) => {
			if (ev.pointerId !== id) return;
			pointer.x = ev.clientX;
			pointer.y = ev.clientY;
			if (!started) {
				if (Math.hypot(pointer.x - start.x, pointer.y - start.y) < 4) return;
				started = true;
				ws.cursor = null;
				ws.hover = null;
				ws.dragging = true;
				try {
					pane.setPointerCapture(id);
				} catch {
					// The pointer is gone already; its release still reaches the window.
				}
				begin();
			}
			follow();
			if (!frame) frame = requestAnimationFrame(scroll);
		};
		const up = (ev: PointerEvent) => ev.pointerId === id && finish(false);
		const stop = () => finish(true);
		const lost = (ev: PointerEvent) => ev.pointerId === id && finish(true);
		const key = (ev: KeyboardEvent) => {
			if (ev.key !== 'Escape') return;
			// Puts it back, and nothing else: the page's own Escape (clear the selection) waits.
			if (started) ev.stopPropagation();
			finish(true);
		};
		window.addEventListener('pointermove', move, true);
		window.addEventListener('pointerup', up, true);
		window.addEventListener('pointercancel', stop, true);
		window.addEventListener('keydown', key, true);
		window.addEventListener('blur', stop);
		pane.addEventListener('lostpointercapture', lost);
		return pointer;
	}

	/** A press on a handle that starts a drag: the main button, off its buttons (but its grip). */
	function grabs(e: PointerEvent) {
		const target = e.target as HTMLElement;
		return (
			e.button === 0 &&
			!(target.closest('button, a, [role="menu"]') && !target.closest('[data-grip]'))
		);
	}

	function grab(e: PointerEvent, section: string, panel: number) {
		if (!grabs(e) || !root) return;
		e.preventDefault();
		const card = (e.currentTarget as HTMLElement).closest<HTMLElement>('[data-panel]')!;
		const grid = card.parentElement!;
		const box = card.getBoundingClientRect();
		const offset = { x: e.clientX - box.left, y: e.clientY - box.top };
		const from = ws.sections.find((s) => s.key === section)!.panels.indexOf(panel);

		/**
		 * Follow the pointer, and move the panel to the slot under it: straight there, however
		 * far the pointer went since the last move.
		 */
		function follow() {
			if (!drag) return;
			const g = grid.getBoundingClientRect();
			drag.x = pointer.x - offset.x - (g.left + card.offsetLeft);
			drag.y = pointer.y - offset.y - (g.top + card.offsetTop);
			// Slots are where panels are laid out, not where an animation shows them.
			for (const el of grid.children as HTMLCollectionOf<HTMLElement>) {
				if (el === card) continue;
				const x = pointer.x - g.left - el.offsetLeft;
				const y = pointer.y - g.top - el.offsetTop;
				if (x >= 0 && y >= 0 && x < el.offsetWidth && y < el.offsetHeight) {
					const to = ws.sections
						.find((s) => s.key === section)!
						.panels.indexOf(Number(el.dataset.panel));
					// An unpinned panel over a pinned one stays put, and so is still there to follow.
					if (!ws.movePanel(section, panel, to)) return;
					rearrange();
					void tick().then(follow);
					return;
				}
			}
		}

		// A pinned panel goes wherever it's put; past an unpinned one, the viewer is asked
		// whether to unpin it once it's let go.
		const id = ws.panelDefs[panel].id;
		let cancelled = false;
		const pointer = track(e, {
			begin: () => {
				drag = { panel, x: 0, y: 0 };
				if (ws.isPinned(panel)) ws.loosePanel = id;
			},
			follow,
			end: () => {
				drag = null;
				if (ws.loosePanel !== id) return;
				if (cancelled) ws.loosePanel = null;
				else ws.settlePinned(section, panel, from);
			},
			cancel: () => {
				cancelled = true;
				rearrange();
				ws.movePanel(section, panel, from);
			}
		});
	}

	/** Keyboard moves, keeping focus on the panel's grip as it changes place. */
	async function nudge(section: string, panel: number, by: -1 | 1) {
		const panels = ws.sections.find((s) => s.key === section)!.panels;
		const i = panels.indexOf(panel);
		if (i + by < 0 || i + by >= panels.length) return;
		// An unpinned panel stays behind the pinned ones.
		const pinned = ws.isPinned(panel);
		if (!pinned && ws.isPinned(panels[i + by])) return;
		// A panel moved past its page's edge goes to the next (or previous) page with it.
		const per = perPage(section);
		const from = firstShown(section);
		if (i + by < from || i + by >= from + per) showFrom(section, from + by * per);
		rearrange();
		if (pinned) ws.loosePanel = ws.panelDefs[panel].id;
		ws.movePanel(section, panel, i + by);
		if (pinned) ws.settlePinned(section, panel, i);
		await tick();
		root?.querySelector<HTMLElement>(`[data-panel="${panel}"] [data-grip]`)?.focus();
	}

	function grabSection(e: PointerEvent, key: string) {
		if (!grabs(e) || !list || !root) return;
		e.preventDefault();
		const el = (e.currentTarget as HTMLElement).closest<HTMLElement>('[data-section]')!;
		const box = el.getBoundingClientRect();
		const offsetX = e.clientX - box.left;
		const offsetY = e.clientY - box.top;
		const sections = list;
		const from = ws.sections.findIndex((s) => s.key === key);
		/**
		 * Where the pointer was in the list at the last move: the same position never moves it
		 * again, while scrolling the list under a still pointer does.
		 */
		let movedAt = { x: NaN, y: NaN };

		/**
		 * Follow the pointer, and move the section past every other whose middle the pointer is
		 * below: straight to its slot, however far the pointer went. Sections differ in height,
		 * so slots are halves, not the boxes themselves. Sections sharing a row (packed) are
		 * passed by the pointer's x within their row: below a row, past all of it. After a move
		 * the layout is read again only to place the section under the pointer, not to move it
		 * again: a move can change which sections share a row, and so their slots.
		 */
		function follow(reorder = true) {
			if (!sectionDrag) return;
			const { top, left } = sections.getBoundingClientRect();
			sectionDrag.x = pointer.x - offsetX - (left + el.offsetLeft);
			sectionDrag.y = pointer.y - offsetY - (top + el.offsetTop);
			const at = { x: pointer.x - left, y: pointer.y - top };
			if (!reorder || (at.x === movedAt.x && at.y === movedAt.y)) return;
			let to = 0;
			for (const other of sections.children as HTMLCollectionOf<HTMLElement>) {
				if (other === el) continue;
				const y = top + other.offsetTop;
				const full = other.offsetWidth >= sections.clientWidth - 1;
				const past = full
					? pointer.y > y + other.offsetHeight / 2
					: pointer.y > y + other.offsetHeight ||
						(pointer.y > y && pointer.x > left + other.offsetLeft + other.offsetWidth / 2);
				if (past) to++;
			}
			if (ws.sections.findIndex((s) => s.key === key) === to) return;
			rearrange();
			movedAt = at;
			ws.moveSection(key, to);
			void tick().then(() => follow(false));
		}

		const pointer = track(e, {
			begin: () => (sectionDrag = { key, x: 0, y: 0 }),
			follow,
			end: () => (sectionDrag = null),
			cancel: () => (rearrange(), ws.moveSection(key, from))
		});
	}

	/** Keyboard moves for a section, keeping focus on its grip. */
	async function nudgeSection(e: KeyboardEvent, key: string) {
		const by = ({ ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 } as const)[
			e.key as 'ArrowLeft'
		];
		if (by == null) return;
		e.preventDefault();
		const i = ws.sections.findIndex((s) => s.key === key);
		if (i + by < 0 || i + by >= ws.sections.length) return;
		rearrange();
		ws.moveSection(key, i + by);
		await tick();
		list?.querySelector<HTMLElement>(`[data-section="${CSS.escape(key)}"] [data-grip]`)?.focus();
	}

	// ------------------------------------------------------------------------------------------
	// Rows per section. A section's bottom edge drags in whole rows of panels; its page holds
	// that many rows of as many panels as fit across.

	/** Rows a section can show: enough for all of its panels, within bounds. */
	const rowsFor = (count: number) =>
		Math.max(ROWS_MIN, Math.min(ROWS_MAX, Math.ceil(count / columns)));

	/** Rows a section shows: as many as asked for, or enough for all of its panels. */
	const rowsShown = (key: string, count: number) => Math.min(ws.sectionRows(key), rowsFor(count));

	function resizeRows(e: PointerEvent, key: string, count: number) {
		if (e.button !== 0 || !root) return;
		e.preventDefault();
		const pane = root;
		const grid = (e.currentTarget as HTMLElement)
			.closest('[data-section]')!
			.querySelector<HTMLElement>('[data-grid]')!;
		const card = grid.firstElementChild as HTMLElement | null;
		// A row is a panel and the gap under it; panels of a section share one height.
		const rowH = (card?.offsetHeight ?? 0) + parseFloat(getComputedStyle(grid).rowGap || '0');
		if (!rowH) return;
		const saved = ws.layout.rows[key] ?? null;
		const rows0 = rowsShown(key, count);
		const max = rowsFor(count);
		const y0 = e.clientY;
		const scroll0 = pane.scrollTop;
		// Kept as shown, so the panels at the top stay there as rows come and go.
		showFrom(key, firstShown(key));

		/** Rows nearest the pointer: whole ones, so the edge snaps from one to the next. */
		function follow() {
			const dy = pointer.y - y0 + pane.scrollTop - scroll0;
			const rows = Math.max(ROWS_MIN, Math.min(max, rows0 + Math.round(dy / rowH)));
			if (rows !== ws.sectionRows(key)) ws.setSectionRows(key, rows, false);
		}

		let cancelled = false;
		const pointer = track(e, {
			begin: () => (rowsDrag = key),
			follow,
			// Saved once, as it was left (or as it was, if it was put back).
			end: () => {
				rowsDrag = null;
				ws.setSectionRows(key, cancelled ? saved : (ws.layout.rows[key] ?? null));
			},
			cancel: () => (cancelled = true)
		});
	}

	function rowsKey(e: KeyboardEvent, key: string, count: number) {
		const by = { ArrowUp: -1, ArrowDown: 1 }[e.key];
		if (by == null) return;
		e.preventDefault();
		const rows = rowsShown(key, count) + by;
		if (rows >= ROWS_MIN && rows <= rowsFor(count)) ws.setSectionRows(key, rows);
	}

	const settle = $derived(prefersReducedMotion.current ? 0 : 200);

	/**
	 * Set for a moment after the viewer moves a panel or section, so only their moves animate.
	 * Anything else that shifts the grid (the page mounting, the saved order loading, the pane
	 * changing width) lands at once: a flip there plays as panels growing out of their old boxes.
	 */
	let rearranging = $state(false);
	let rearrangeTimer: ReturnType<typeof setTimeout> | undefined;
	function rearrange() {
		rearranging = true;
		clearTimeout(rearrangeTimer);
		rearrangeTimer = setTimeout(() => (rearranging = false), settle + 50);
	}
	$effect(() => () => clearTimeout(rearrangeTimer));
</script>

<!-- Scrolling moves panels under a still pointer; drop the stale crosshair rather than lie.
     Visibility transitions with opacity, so the pane stays laid out (and its charts keep
     painting in idle time) while hidden behind the table. While something is dragged the pane
     holds the pointer and nothing in it reacts to hover. -->
<div
	class={[
		'pane absolute right-0 bottom-0 z-4 overflow-y-auto overscroll-contain bg-background px-5 pb-10',
		below
			? 'top-(--table-h) left-0 shadow-[0_-1px_0_var(--divider)]'
			: beside
				? 'top-0 left-[var(--pane-left,var(--name-w))] shadow-[-1px_0_0_var(--divider)]'
				: 'top-0 left-0',
		'transition-[opacity,translate,visibility] duration-150 ease-out',
		shown ? 'visible translate-x-0 opacity-100' : 'invisible translate-x-3 opacity-0',
		ws.dragging && (rowsDrag ? 'cursor-row-resize' : 'cursor-grabbing')
	]}
	style:padding-top="{beside && !below ? BAND_H : 0}px"
	style:--section-h="{HEAD_H}px"
	bind:this={root}
	bind:clientHeight={paneHeight}
	inert={!shown}
	onscroll={() => {
		if (ws.cursor) ws.cursor = null;
	}}
>
	<!-- Sections flow on the panels' column grid: a section with fewer panels than a row fits
	     takes only their columns, so small sections share a row (lr | train | val); the rest
	     span it. -->
	<div
		class={[`relative grid ${TRACKS} gap-x-3`, ws.dragging && 'pointer-events-none']}
		bind:this={list}
		{@attach observeColumns}
	>
		{#each ws.sections as sec (sec.key)}
			{@const name = sectionLabel(sec.key)}
			{@const count = sec.panels.length}
			{@const per = perPage(sec.key)}
			{@const from = pageStart(ws.sectionStart[sec.key] ?? 0, per, count)}
			{@const slice = sec.panels.slice(from, from + per)}
			{@const open = !ws.collapsed.has(sec.key)}
			{@const moving = sectionDrag?.key === sec.key}
			{@const rows = rowsShown(sec.key, count)}
			{@const resizing = rowsDrag === sec.key}
			{@const span = open ? count : 1}
			{@const packed = pack && span < columns}
			<!-- A section being dragged folds to its header (its panels stay mounted), so the others
			     are within reach. -->
			<section
				class={['relative min-w-0', moving ? 'z-3' : 'transition-transform']}
				style:grid-column={packed ? `span ${span}` : '1 / -1'}
				style:transform={moving ? `translate(${sectionDrag!.x}px, ${sectionDrag!.y}px)` : null}
				style:transition-duration={moving ? null : `${settle}ms`}
				data-section={sec.key}
				animate:flip={{ duration: moving || !rearranging ? 0 : settle }}
			>
				<!-- Edge to edge, so the first one continues the runs table's header line. The
				     header is the section's handle; its buttons keep their clicks. -->
				<!-- svelte-ignore a11y_no_static_element_interactions -->
				<header
					class={[
						'group/section relative flex h-(--section-h) items-center gap-1 border-b bg-background',
						packed ? 'pl-5' : '-mx-5 px-5',
						moving ? 'cursor-grabbing shadow-popover' : 'cursor-grab'
					]}
					onpointerdown={(e) => grabSection(e, sec.key)}
				>
					<button
						class={[
							'absolute top-1/2 left-0.5 grid h-6 w-4 -translate-y-1/2 cursor-[inherit] place-items-center rounded-xs text-faint transition-opacity hover:text-muted-foreground focus-visible:opacity-100',
							moving ? 'opacity-100' : 'opacity-0 group-hover/section:opacity-100'
						]}
						data-grip
						aria-label={t('charts.moveSection', { section: name })}
						{@attach hint(t('charts.dragToMove'))}
						onkeydown={(e) => nudgeSection(e, sec.key)}
					>
						<Icon name="grip-vertical" size="sm" />
					</button>
					<Button
						variant="ghost"
						class="mr-auto -ml-2 h-7 min-w-0 shrink gap-1.5 rounded-md px-2 aria-expanded:bg-transparent hover:aria-expanded:bg-muted"
						onclick={() => ws.toggleSection(sec.key)}
						aria-expanded={open}
					>
						<Icon
							name="chevron-down"
							class={['text-muted-foreground transition-transform', !open && '-rotate-90']}
						/>
						<h2 class="truncate text-body font-medium" {@attach hint(name)}>
							{name}
						</h2>
						<span class="text-body font-normal text-muted-foreground tabular-nums">{count}</span>
					</Button>
					{#if open && count > per}
						<span class="mr-1 text-body text-muted-foreground tabular-nums">
							{t('charts.shownOf', { from: from + 1, to: from + slice.length, total: count })}
						</span>
						<Button
							variant="quiet"
							size="icon-bar"
							aria-label={t('charts.previousPanels')}
							disabled={from === 0}
							onclick={() => showFrom(sec.key, from - per)}
							icon="chevron-left"
						/>
						<Button
							variant="quiet"
							size="icon-bar"
							aria-label={t('charts.nextPanels')}
							disabled={from + per >= count}
							onclick={() => showFrom(sec.key, from + per)}
							icon="chevron-right"
						/>
					{/if}
				</header>
				{#if open}
					<div
						class={['relative grid gap-3 pt-3 pb-4', !packed && TRACKS, moving && 'hidden']}
						style:grid-template-columns={packed ? `repeat(${span}, minmax(0, 1fr))` : null}
						data-grid
					>
						{#each slice as p (ws.panelDefs[p].id)}
							{@const dragging = drag?.panel === p}
							<div
								class={['min-w-0', dragging ? 'relative z-2' : 'transition-transform']}
								style:transform={dragging ? `translate(${drag!.x}px, ${drag!.y}px)` : null}
								style:transition-duration={dragging ? null : `${settle}ms`}
								data-panel={p}
								animate:flip={{ duration: dragging || !rearranging ? 0 : settle }}
							>
								{#if deferCards && !mounted.has(ws.panelDefs[p].id)}
									<a
										class="block rounded-xl border border-divider px-4 py-2 text-body font-medium"
										style:height="{ws.heightOf(sec.key) + 58}px"
										href={panelHref(p)}
										onclick={(e) => onfullscreen(p, e)}
										{@attach watchCard}>{ws.panelDefs[p].title}</a
									>
								{:else}
									<PanelCard
										panel={p}
										{active}
										{root}
										{dragging}
										onpaint={deferCards && ws.page.historyPending && paintedPage !== ws.page
											? firstPaint
											: undefined}
										fullscreenHref={panelHref(p)}
										onfullscreen={(e) => onfullscreen(p, e)}
										ongrab={(e) => grab(e, sec.key, p)}
										onnudge={(by) => nudge(sec.key, p, by)}
									/>
								{/if}
							</div>
						{/each}
					</div>
					{#if !moving && count > columns}
						<!-- The section's bottom edge: rows of panels a page shows. A rule across the
						     section between it and the next, where a panel's own (shorter) height grip
						     isn't; double-click goes back to the default. A focusable separator is
						     ARIA's window splitter: arrow keys add and remove rows too. -->
						<!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
						<div
							class={[
								'group/rows absolute inset-x-0 -bottom-1.5 z-1 grid h-3 cursor-row-resize touch-none place-items-center outline-none',
								'before:absolute before:inset-x-0 before:top-1/2 before:h-px before:transition-colors',
								resizing
									? 'before:bg-ring'
									: 'before:bg-transparent hover:before:bg-border focus-visible:before:bg-ring'
							]}
							role="separator"
							aria-orientation="horizontal"
							aria-label={t('charts.rowsOf', { section: name })}
							aria-valuenow={rows}
							aria-valuetext={t('charts.rows', { n: rows })}
							aria-valuemin={ROWS_MIN}
							aria-valuemax={rowsFor(count)}
							tabindex="0"
							{@attach hint(t('charts.dragRows'))}
							onpointerdown={(e) => resizeRows(e, sec.key, count)}
							ondblclick={() => ws.setSectionRows(sec.key, null)}
							onkeydown={(e) => rowsKey(e, sec.key, count)}
						>
							<span
								class={[
									'relative rounded-full border bg-background px-2 text-micro leading-4 text-muted-foreground tabular-nums transition-opacity',
									resizing
										? 'border-ring text-foreground opacity-100'
										: 'opacity-0 group-hover/rows:opacity-100 group-focus-visible/rows:opacity-100'
								]}
								aria-hidden="true"
							>
								{t('charts.rows', { n: rows })}
							</span>
						</div>
					{/if}
				{/if}
			</section>
		{/each}
	</div>
</div>

<!-- A pinned panel left past unpinned ones. Closing it any other way puts the panel back. -->
<ConfirmDialog
	bind:open={
		() => ws.unpinAsk != null,
		(open) => {
			if (!open) ws.answerUnpin(false);
		}
	}
	title={t('charts.unpinTitle')}
	description={ws.unpinAsk
		? t('charts.unpinBody', { title: ws.panels[ws.unpinAsk.panel].title })
		: undefined}
	confirmLabel={t('charts.unpin')}
	cancelLabel={t('charts.keepPinned')}
	onconfirm={() => ws.answerUnpin(true)}
/>
