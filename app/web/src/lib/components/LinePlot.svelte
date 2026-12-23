<script lang="ts">
	import { Icon, hint } from '@cerulean-works/ui';
	import { curvesState, showPanelCurves, showZoom } from '#lib/data/page-reads.ts';
	import {
		computeDomain,
		drawBase,
		drawOverlay,
		prepare,
		stepFromX,
		yToPx,
		type PlotSeries
	} from '#lib/chart/engine.ts';
	import { meanLine } from '#lib/chart/aggregate.ts';
	import { formatX, formatXTick, formatXValue } from '#lib/chart/axes.ts';
	import { forecastOf } from '#lib/chart/forecast.ts';
	import { placeTip, Readout, tipSide, type TipBox } from '#lib/chart/readout.ts';
	import { cancel, schedule } from '#lib/chart/scheduler.ts';
	import { pointAt, SNAP_PX, smoothed, smooths, snapStep, type Series } from '#lib/chart/series.ts';
	import { t } from '#lib/i18n/index.ts';
	import { panelSmoothing } from '#lib/workspace/layout.ts';
	import { FORECAST_TIMES } from '#lib/workspace/panels.ts';
	import { appearance } from '#lib/appearance.svelte.ts';
	import { formatMetric, formatTick, sameItems } from '#lib/utils.ts';
	import {
		getWorkspace,
		type Cursor,
		type PanelView,
		type Surface,
		type XRange
	} from '#lib/workspace/workspace.svelte.ts';
	import { panelElement, pointLabel, type CommentPoint } from '#lib/comments.ts';
	import { getComments } from '#lib/comments.svelte.ts';
	import PlotPins from './comments/PlotPins.svelte';
	import PlotTooltip, { TIP_METRICS, TIP_WIDTH, type Tip, type TipRow } from './PlotTooltip.svelte';

	interface Props {
		panel: number;
		surface: Surface;
		/** False while the plot is covered (table view, or a full-screen panel on top). */
		active: boolean;
		/** Intersection root for on-screen detection. */
		root?: HTMLElement | null;
		/** The first visible draw with the panel's initial curves resolved. */
		onpaint?: () => void;
		/** The panel with unsaved settings, for the editor's preview; else as saved. */
		view?: PanelView;
	}

	let { panel, surface, active, root = null, onpaint, view: preview }: Props = $props();

	/**
	 * A line: one run's curve of one of the panel's metrics, or the mean of several runs' with
	 * its band (`rows`, `label`: see `Workspace.lines`), or its forecast.
	 */
	type Line = PlotSeries & {
		metric: number;
		forecast?: boolean;
		rows?: readonly number[];
		label?: string | null;
	};

	const ws = getWorkspace();
	const comments = getComments();
	// Canvas colors come from the theme tokens (read once the plot is in the document, and again
	// when the page turns light or dark).
	const LIGHT = { ink: '#1a1c21', paper: '#ffffff', wash: '#cce7fb' };
	let palette = $state(LIGHT);

	const view = $derived(preview ?? ws.panels[panel]);
	const config = $derived(view.config);
	const log = $derived(config.log ?? false);
	/** The x axis; curves are put on it (see #lib/chart/axes.ts) as they're read. */
	const axis = $derived(ws.axisOf(view));
	const zoom = $derived(ws.zoomOf(panel, axis.id));
	const smoothing = $derived(panelSmoothing(config) ?? ws.smoothing);
	const smoothes = $derived(smooths(smoothing));
	const showOriginal = $derived(config.showOriginal ?? ws.showOriginal);
	const ignoreOutliers = $derived(config.ignoreOutliers ?? ws.ignoreOutliers);

	/** Whose zoom reads this plot's are: the editor's preview zooms apart from its panel. */
	const zoomKey = $derived(preview ? `${view.id}:preview` : view.id);
	/** The curves read for the range shown (D264), drawn over the page's there. */
	const zoomed = $derived.by(() => {
		const z = ws.zoomed.get(zoomKey);
		return z && z.axis === axis.id ? z : null;
	});

	// Rebuilt whenever live points arrive for the panel's metrics (its version changes), which
	// also gives the base layer new inputs to repaint with.
	const series = $derived.by((): Line[] => {
		void ws.version(view);
		const out: Line[] = [];
		const band = ws.style?.band ?? 'std';
		for (const { row, rows, label } of ws.lines) {
			view.metrics.forEach((metric, k) => {
				const color = ws.lineColor(view, row, k);
				if (rows.length > 1) {
					const curves = rows
						.map((r) => ws.lineSeries(r, metric, axis, zoomed))
						.filter((s): s is Series => !!s?.n);
					if (!curves.length) return;
					out.push({ row, rows, label, metric, color, ...meanLine(curves, smoothing, band) });
					return;
				}
				const s = ws.lineSeries(row, metric, axis, zoomed);
				if (!s?.n) return;
				out.push({ row, metric, color, series: s, values: smoothed(s, smoothing) });
			});
		}
		return out;
	});

	/**
	 * Each line's forecast past its last point (see #lib/chart/forecast.ts), when the panel
	 * forecasts: only logged metrics, and not on wall time, where a power law means nothing.
	 */
	const forecasting = $derived(
		view.stream === 'history' && (config.forecast ?? ws.forecast) && axis.kind !== 'time'
	);
	const forecasts = $derived.by((): Line[] => {
		if (!forecasting) return [];
		let last = -Infinity;
		for (const l of series) last = Math.max(last, l.series.lastStep);
		const to = config.forecastTo ?? (config.forecastTimes ?? FORECAST_TIMES) * last;
		const out: Line[] = [];
		for (const l of series) {
			const f = forecastOf(l.series, to);
			if (f) out.push({ ...l, series: f, values: f.y, band: undefined, forecast: true });
		}
		return out;
	});
	/** Every line that reads out under the cursor: the lines, then their forecasts. */
	const readable = $derived(forecasts.length ? [...series, ...forecasts] : series);

	// Plot size in CSS pixels, measured after mount (0 during SSR).
	let area = $state<HTMLDivElement>();
	let base = $state<HTMLCanvasElement>();
	let overlay = $state<HTMLCanvasElement>();
	let w = $state(0);
	let h = $state(0);
	let dpr = $state(1);
	let onScreen = $state(false);
	$effect(() => {
		if (!active || !onScreen) return;
		showPanelCurves(ws, view, axis);
	});

	/** Whether this panel's curves are still on their way (#215, D241, D269). */
	const curves = $derived(curvesState(ws, view.metrics));
	// "Loading…" only once a read is slow (the Doherty threshold): a quick one shows the empty
	// frame and then the curves, with nothing flashed in between.
	let slow = $state(false);
	$effect(() => {
		if (curves !== 'loading') {
			slow = false;
			return;
		}
		const timer = setTimeout(() => (slow = true), 400);
		return () => clearTimeout(timer);
	});

	/**
	 * The range to read in more detail (D264): the drag-zoom, else the panel's set range on
	 * this axis (an unset end open), else none.
	 */
	const detailRange = $derived.by((): XRange | null => {
		if (zoom) return zoom;
		const { xMin, xMax } = config;
		if (xMin == null && xMax == null) return null;
		const on = config.xRangeAxis ?? (view.stream === 'system' ? '_runtime' : '_step');
		return on === axis.id ? [xMin ?? -Infinity, xMax ?? Infinity] : null;
	});
	$effect(() => {
		// Read on screen only; going back to the page's curves needs no read.
		if (detailRange && (!active || !onScreen)) return;
		// A set range is read once the panel's own curves are in (read on show, #215, D269).
		void ws.curvesRead;
		showZoom(ws, zoomKey, view, axis, detailRange);
	});

	// Grid cards use fixed tick counts so server and client render identical axes; the larger
	// plots scale their ticks with their measured size.
	const tickCounts = $derived(
		surface !== 'grid' && w && h
			? {
					xTicks: Math.min(12, Math.max(4, Math.round(w / 110))),
					yTicks: Math.min(8, Math.max(4, Math.round(h / 80)))
				}
			: { xTicks: 5, yTicks: 4 }
	);
	/**
	 * The x range shown: the viewer's drag-zoom, else the panel's set range (an unset end
	 * follows the data) if it was set on this axis, else null for the data's own.
	 */
	const xRange = $derived.by((): XRange | null => {
		if (zoom) return zoom;
		const { xMin, xMax } = config;
		if (xMin == null && xMax == null) return null;
		const on = config.xRangeAxis ?? (view.stream === 'system' ? '_runtime' : '_step');
		if (on !== axis.id) return null;
		let lo = Infinity;
		let hi = -Infinity;
		for (const { series: s } of readable) {
			if (!s.n) continue;
			lo = Math.min(lo, s.firstStep);
			hi = Math.max(hi, s.lastStep);
		}
		if (!Number.isFinite(lo)) [lo, hi] = [0, 1];
		const a = xMin ?? Math.min(lo, xMax! - 1);
		const b = xMax ?? Math.max(hi, a + 1);
		return [a, b > a ? b : a + 1];
	});
	const yRange = $derived(
		config.yMin != null || config.yMax != null
			? ([config.yMin ?? null, config.yMax ?? null] as const)
			: null
	);
	const domain = $derived(
		computeDomain(series, {
			zoom: xRange,
			log,
			xKind: axis.kind,
			ignoreOutliers,
			yRange,
			forecasts,
			...tickCounts
		})
	);

	// Axis titles: what the panel sets, else the x axis' name (`Step`, `train/global_step`...),
	// which W&B shows under every chart's x ticks.
	const xLabel = $derived(config.xLabel ?? axis.label);
	const yLabel = $derived(config.yLabel ?? null);
	/** Plot area insets in CSS pixels: the y tick gutter, and the x tick band and title below. */
	const gutter = $derived((surface === 'grid' ? 46 : 64) + (yLabel ? 16 : 0));
	const below = $derived(surface === 'grid' ? 36 : 38);
	const PLOT_TOP = 6;

	const pct = (v: number, lo: number, hi: number) => ((v - lo) / (hi - lo)) * 100;
	const yTicks = $derived(
		domain.yTicks.values
			.filter((t) => t >= domain.y0 && t <= domain.y1)
			.map((t) => ({
				t,
				top: 100 - pct(t, domain.y0, domain.y1),
				label: log
					? formatTick(10 ** t, 10 ** t, view.format)
					: formatTick(t, domain.yTicks.step, view.format)
			}))
	);
	const xTicks = $derived(
		domain.xTicks.values
			.filter((t) => t >= domain.x0 && t <= domain.x1)
			.map((t) => ({
				t,
				left: pct(t, domain.x0, domain.x1),
				label: formatXTick(axis, t, domain.xTicks.step)
			}))
	);

	// ------------------------------------------------------------------------------------------
	// Canvas lifecycle

	function observe(el: HTMLDivElement) {
		$effect(() => {
			void appearance.dark;
			const css = getComputedStyle(el);
			palette = {
				ink: css.getPropertyValue('--foreground').trim() || LIGHT.ink,
				paper: css.getPropertyValue('--background').trim() || LIGHT.paper,
				wash: css.getPropertyValue('--selection').trim() || LIGHT.wash
			};
		});
		const ro = new ResizeObserver(([entry]) => {
			w = entry.contentRect.width;
			h = entry.contentRect.height;
			dpr = Math.min(window.devicePixelRatio || 1, 2);
		});
		ro.observe(el);
		const io = new IntersectionObserver(([entry]) => (onScreen = entry.isIntersecting), {
			root,
			rootMargin: '200px 0px'
		});
		io.observe(el);
		return () => {
			ro.disconnect();
			io.disconnect();
		};
	}

	const lineWidth = $derived(config.lineWidth ?? (surface === 'grid' ? 1.25 : 1.5));

	const key = {};
	/** Inputs of the last painted base layer; identical inputs never repaint. */
	let painted: unknown[] = [];
	$effect(() => {
		if (ws.page.layout && (!active || !onScreen)) return;
		const inputs = [base, series, forecasts, domain, w, h, dpr, smoothes, showOriginal, lineWidth];
		const priority = active && onScreen ? 'urgent' : 'idle';
		const notify = onpaint && priority === 'urgent' && curves === 'ready' ? onpaint : undefined;
		if (!base || !w || !h || (!notify && sameItems(inputs, painted))) return;
		const canvas = base;
		const opts = {
			smoothing: smoothes,
			showOriginal,
			zoomed: !!xRange,
			lineWidth,
			forecasts
		};
		const s = series;
		const d = domain;
		const [cw, ch, cdpr] = [w, h, dpr];
		schedule(
			key,
			() => {
				const surf = prepare(canvas, cw, ch, cdpr);
				if (surf) {
					drawBase(surf, s, d, opts);
					notify?.();
				}
				painted = inputs;
			},
			priority
		);
	});

	$effect(() => () => cancel(key));

	// ------------------------------------------------------------------------------------------
	// Pointer: synced crosshair, nearest-line focus, drag to zoom, Shift-drag to comment on a
	// range, click to pin.

	let dragFrom = $state<number | null>(null);
	let dragTo = $state<number | null>(null);
	let ownsHover = false;

	/**
	 * The cursor as this plot follows it. On the hovered plot's x axis, at its x. On another,
	 * through the history row under the pointer (both plots of logged metrics): each run at its
	 * own x here (`xs`, by page row), the crosshair at the hovered run's (else the first run's).
	 * System metrics, sampled on a timer, only follow plots on their own axis.
	 */
	const cursor = $derived.by((): (Cursor & { xs: Float64Array | null }) | null => {
		const c = ws.cursor;
		if (!c) return null;
		if (c.axis === axis.id) return { ...c, xs: null };
		if (!c.rows || view.stream !== 'history') return null;
		const rows = c.rows;
		const xs = new Float64Array(rows.length).fill(NaN);
		let first = NaN;
		for (const row of ws.visible) {
			if (row >= rows.length || Number.isNaN(rows[row])) continue;
			const x = ws.xAtHistoryStep(row, axis, rows[row]);
			xs[row] = x;
			if (Number.isNaN(first)) first = x;
		}
		const at = c.nearest != null && c.nearest < xs.length ? xs[c.nearest] : NaN;
		const step = Number.isNaN(at) ? first : at;
		return Number.isNaN(step) ? null : { ...c, step, xs };
	});
	const here = $derived(cursor?.panel === panel && cursor.surface === surface);

	/** How far from the cursor (in x units) a point reads out: a few pixels of this plot. */
	const tol = $derived(w ? (SNAP_PX * (domain.x1 - domain.x0)) / w : 0);

	/**
	 * Lines drawn over the others: the focused run's, or only the line under the pointer when
	 * it is in this plot (one run's eight GPUs are told apart that way).
	 */
	const focused = $derived.by((): Line[] => {
		const f = ws.focus;
		if (f == null) return [];
		const mine = series.filter((s) => (s.rows ? s.rows.includes(f) : s.row === f));
		if (here && cursor!.nearest === f && cursor!.line != null) {
			const hit = mine.find((s) => s.metric === cursor!.line);
			if (hit) return [hit];
		}
		return mine;
	});

	/**
	 * Every line's point at the cursor, wherever it is: in this plot, or in another on the same
	 * x axis. A lookup per line into buffers kept across frames, so following the cursor never
	 * retraces the lines, and allocates little.
	 */
	const readout = new Readout();

	/**
	 * This plot's tooltip: its lines' values at the crosshair, in every plot on the hovered
	 * plot's x axis (as on W&B), not only the hovered one. Set as the overlay is drawn.
	 */
	let tip = $state.raw<Tip | null>(null);
	// None while something is dragged over the plots, nor in grid cards behind the editor.
	const tips = $derived(
		!ws.dragging && !comments?.floating && !(surface === 'grid' && ws.editing != null)
	);

	/**
	 * The tooltip for the readings just taken: rows sorted high to low, windowed around the
	 * focused line, beside the crosshair, as many rows as fit in the plot. The hovered plot's
	 * (and in the grid every plot's: `float`) floats over the page, so its card doesn't clip it
	 * and it can sit beside the crosshair outside the plot, rather than over the lines. The
	 * hovered plot's is stacked over the others'.
	 */
	function layoutTip(
		lines: readonly Line[],
		step: number,
		fy: number,
		fx: number,
		d: typeof domain,
		[cw, ch]: [number, number],
		float: boolean,
		hovered: boolean
	): Tip | null {
		const n = readout.count;
		if (!n) return null;
		const x = ((step - d.x0) / (d.x1 - d.x0)) * cw;
		if (!(x >= 0 && x <= cw)) return null;
		const size = surface === 'grid' ? 'compact' : 'roomy';
		const order = readout.order;
		let at = -1;
		for (let r = 0; r < n; r++)
			if (readout.focused[order[r]]) {
				at = r;
				break;
			}
		// In the grid, every plot's tooltip sits alike: on the side the hovered pointer decides,
		// top-aligned with the plot area. Full screen, it follows the pointer.
		const side = surface === 'grid' ? tipSide(fx) : null;
		// The box, and the crosshair's point (or the plot area's top), in its coordinates: the
		// window's, or the plot's.
		const plot = {
			x: gutter + x,
			y: PLOT_TOP + (side ? 0 : fy * ch),
			w: gutter + cw + 6,
			h: PLOT_TOP + ch + below
		};
		let box: TipBox | null = null;
		if (float && area) {
			const rect = area.getBoundingClientRect();
			// Only what the pane shows of the plot: none for a plot scrolled out of it, and the
			// pane's top for one partly scrolled under it.
			const shown = root?.getBoundingClientRect();
			const top = Math.max(rect.top, shown?.top ?? 0);
			const bottom = Math.min(rect.bottom, shown?.bottom ?? window.innerHeight);
			if (!(bottom > top)) return null;
			box = {
				x: rect.left + x,
				y: side ? top : rect.top + fy * ch,
				w: window.innerWidth,
				h: window.innerHeight
			};
		}
		const { fit, width, ...pos } = placeTip(n, at, plot, TIP_METRICS[size], TIP_WIDTH[size], {
			float: box,
			side
		});
		const fmt = view.format;
		const raw = smoothes;
		const byMetric = ws.byMetric(view);
		const several = view.metrics.length > 1;
		const rows: TipRow[] = [];
		for (let r = fit.start; r < fit.start + fit.rows; r++) {
			const k = order[r];
			const line = lines[readout.line[k]];
			const label = ws.meta.metrics[line.metric].label;
			const xAt = readout.step[k];
			rows.push({
				key: `${line.row}:${line.metric}${line.forecast ? ':forecast' : ''}`,
				color: line.color,
				value: formatMetric(readout.value[k], fmt),
				raw: raw && !line.forecast ? formatMetric(line.series.y[readout.point[k]], fmt) : null,
				forecast: !!line.forecast,
				name: byMetric ? label : (line.label ?? ws.page.runs[line.row].name),
				metric: !byMetric && several ? label : null,
				step: xAt !== step ? formatXValue(axis, xAt) : null,
				focused: readout.focused[k] === 1
			});
		}
		return {
			...pos,
			width,
			header: formatX(axis, step),
			rows,
			above: fit.above,
			below: fit.below,
			float,
			hovered
		};
	}

	const overlayKey = {};
	$effect(() => {
		const ready = overlay && w && h && active && onScreen;
		if (!ready) {
			// Covered or scrolled away: no tooltip, nor a pending one to come back.
			cancel(overlayKey);
			tip = null;
			return;
		}
		const canvas = overlay!;
		const size: [number, number] = [w, h];
		const cdpr = dpr;
		const d = domain;
		const c = cursor;
		const lines = readable;
		const focus = focused;
		const within = tol;
		const withTip = tips;
		// Every grid plot's tooltip floats over the page, so no card clips it; full screen and
		// in the editor, only the hovered plot's.
		const float = here || surface === 'grid';
		const hovered = here;
		const opts = {
			focus,
			markers: readout,
			crosshair: c?.step ?? null,
			selection:
				dragFrom != null && dragTo != null ? ([dragFrom, dragTo] as [number, number]) : null,
			zoomed: !!xRange,
			dim: ws.focus != null,
			...palette
		};
		// In the next frame, as one draw however many moves came before it: hovering one plot
		// redraws every plot on its x axis, and lays out its tooltip.
		schedule(
			overlayKey,
			() => {
				const xs = c?.xs;
				if (c) readout.read(lines, xs ? (j) => xs[lines[j].row] : c.step, within, focus);
				else readout.clear();
				const surf = prepare(canvas, size[0], size[1], cdpr);
				if (surf) drawOverlay(surf, d, opts);
				tip = withTip && c ? layoutTip(lines, c.step, c.fy, c.fx, d, size, float, hovered) : null;
			},
			'urgent'
		);
	});

	$effect(() => () => cancel(overlayKey));

	function local(e: PointerEvent | MouseEvent) {
		const rect = area!.getBoundingClientRect();
		return {
			x: Math.max(0, Math.min(rect.width, e.clientX - rect.left)),
			y: e.clientY - rect.top
		};
	}

	/** The line nearest the pointer, within a few dozen pixels of it, with a point at `step`. */
	function nearestLine(step: number, y: number): Line | null {
		let best: Line | null = null;
		let bestDist = surface === 'grid' ? 40 : 60;
		for (const s of readable) {
			const i = pointAt(s.series, step, tol);
			if (i < 0) continue;
			const v = s.values[i];
			if (!Number.isFinite(v)) continue;
			const dist = Math.abs(yToPx(domain, h, v) - y);
			if (dist < bestDist) {
				bestDist = dist;
				best = s;
			}
		}
		return best;
	}

	function onpointermove(e: PointerEvent) {
		// Something is being moved or resized over the plots: no crosshair until it lands.
		if (!area || !w || ws.dragging) return;
		const { x, y } = local(e);
		if (dragFrom != null) dragTo = x;
		// Read out where a line logged a point, as W&B does: sparse lines (an eval every few
		// hundred steps, a metric logged once) have no point under most of the plot.
		const raw = stepFromX(domain, w, x);
		const snapped = snapStep(
			readable.map((s) => s.series),
			raw
		);
		const step = snapped >= domain.x0 && snapped <= domain.x1 ? snapped : raw;
		const line = nearestLine(step, y);
		const nearest = line?.row ?? null;
		// The history row under the pointer, per run, for plots on other x axes to follow.
		let rows: Float64Array | null = null;
		if (view.stream === 'history') {
			rows = new Float64Array(ws.page.runs.length).fill(NaN);
			for (const row of ws.visible) rows[row] = ws.historyStepAt(row, axis, step);
		}
		ws.cursor = {
			step,
			tol,
			rows,
			axis: axis.id,
			panel,
			view,
			surface,
			fy: Math.max(0, Math.min(1, y / h)),
			fx: Math.max(0, Math.min(1, x / w)),
			nearest,
			line: line?.metric ?? null
		};
		if (ws.hover !== nearest) ws.hover = nearest;
		ownsHover = true;
	}

	function onpointerleave() {
		if (dragFrom != null) return;
		ws.cursor = null;
		if (ownsHover) ws.hover = null;
		ownsHover = false;
	}

	function onpointerdown(e: PointerEvent) {
		if (e.button !== 0 || !area) return;
		(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
		onpointermove(e); // a tap comes with no move before it
		dragFrom = dragTo = local(e).x;
	}

	function onpointerup(e: PointerEvent) {
		if (dragFrom == null) return;
		const from = dragFrom;
		const to = local(e).x;
		dragFrom = dragTo = null;
		if (Math.abs(to - from) > 5) {
			const a = stepFromX(domain, w, Math.min(from, to));
			const b = stepFromX(domain, w, Math.max(from, to));
			if (!(b > a)) return;
			if (e.shiftKey && commentable) {
				// Steps are whole, and a range has at least one; the ends of other axes stay as drawn.
				const [start, end] = axis.kind === 'step' ? [Math.floor(a), Math.ceil(b)] : [a, b];
				comment({ kind: 'range', axis: axis.id, start, end });
			} else ws.setZoom(panel, [a, b], axis.id);
		} else if (commentable && comments?.active) {
			const point = commentPoint();
			// On a zoomed plot this may be the first click of two, which reset it.
			if (ws.zoomOf(panel) == null) comment(point);
			else {
				clearTimeout(composing);
				composing = setTimeout(() => comment(point), 300);
			}
		} else if (ws.cursor?.nearest != null) {
			ws.togglePin(ws.cursor.nearest);
		}
		const { y } = local(e);
		if (y < 0 || y > h) onpointerleave();
	}

	// ------------------------------------------------------------------------------------------
	// Comments: a pin per thread on its line's point, a band over a range.

	const element = $derived(panelElement(view.id));

	const commentable = $derived(!!comments?.page && element != null && surface !== 'editor');

	let composing: ReturnType<typeof setTimeout> | undefined;
	$effect(() => () => clearTimeout(composing));

	function comment(point: CommentPoint | null) {
		if (element) comments?.compose(element, point);
		ws.cursor = null;
		ws.hover = null;
	}

	/** The point under the cursor, on the line nearest it; null comments on the panel as a whole. */
	function commentPoint(): CommentPoint | null {
		const c = ws.cursor;
		const line = series.find((l) => l.row === c?.nearest && l.metric === c.line && !l.rows);
		if (!c || !line) return null;
		const step = ws.ownXAt(line.row, view.stream, axis, c.step);
		const metric = ws.meta.metrics[line.metric].key;
		return Number.isFinite(step)
			? { kind: 'step', run: ws.page.runs[line.row].id, metric, step }
			: null;
	}

	function placePin(p: CommentPoint) {
		if (p.kind === 'range') {
			const left = Math.max(p.start, domain.x0);
			const right = Math.min(p.end, domain.x1);
			if (p.axis !== axis.id || !(right > left)) return null;
			const at = pct(left, domain.x0, domain.x1);
			return { left: at, top: 0, width: pct(right, domain.x0, domain.x1) - at };
		}
		if (p.kind !== 'step') return null;
		const line = series.find(
			(l) =>
				!l.rows && ws.page.runs[l.row].id === p.run && ws.meta.metrics[l.metric].key === p.metric
		);
		if (!line) return null;
		const x = ws.xAtOwn(line.row, view.stream, axis, p.step);
		if (!(x >= domain.x0 && x <= domain.x1)) return null;
		const y = line.values[line.series.indexNear(x)];
		if (!Number.isFinite(y)) return null;
		return {
			left: pct(x, domain.x0, domain.x1),
			top: Math.max(0, Math.min(100, yToPx(domain, 100, y)))
		};
	}

	const pinWhere = (p: CommentPoint) => {
		const run = 'run' in p ? ws.page.runs.find((r) => r.id === p.run)?.name : null;
		return `${view.title} · ${pointLabel(element!, p, run)}`;
	};

	function onpointercancel() {
		dragFrom = dragTo = null;
	}

	function ondblclick() {
		clearTimeout(composing);
		ws.setZoom(panel, null);
	}

	/** Snapshot of both layers on a paper background, for "Download PNG". */
	export function snapshot(): HTMLCanvasElement | null {
		if (!base || !overlay) return null;
		const out = document.createElement('canvas');
		out.width = base.width;
		out.height = base.height;
		const ctx = out.getContext('2d')!;
		ctx.fillStyle = palette.paper;
		ctx.fillRect(0, 0, out.width, out.height);
		ctx.drawImage(base, 0, 0);
		ctx.drawImage(overlay, 0, 0);
		return out;
	}

	// Lines are grouped by run, so runs are counted where the row changes.
	const runs = $derived(series.filter((s, i) => i === 0 || series[i - 1].row !== s.row).length);
</script>

<!-- Axes are DOM positioned in percent of the plot area, so they render on the server. Axis
     titles widen the gutter (y) and deepen the tick band (x) they sit in. -->
<div
	class={[
		'plot relative h-full min-h-0 text-muted-foreground tabular-nums select-none',
		surface === 'grid' ? 'text-micro' : 'text-small'
	]}
	style:--gutter="{gutter}px"
	style:--below="{below}px"
>
	{#if yLabel}
		<span
			class="absolute top-[calc(50%_-_var(--below)/2)] left-2 max-w-48 -translate-x-1/2 -translate-y-1/2 -rotate-90 truncate whitespace-nowrap text-foreground/80"
			{@attach hint(yLabel)}>{yLabel}</span
		>
	{/if}
	<div
		class="absolute top-1.5 bottom-(--below) left-0 w-[calc(var(--gutter)-8px)]"
		aria-hidden="true"
	>
		{#each yTicks as tick (tick.t)}
			<span class="absolute right-0 -translate-y-1/2 whitespace-nowrap" style:top="{tick.top}%"
				>{tick.label}</span
			>
		{/each}
	</div>
	<div
		class="area absolute top-1.5 right-1.5 bottom-(--below) left-(--gutter)"
		bind:this={area}
		{@attach observe}
	>
		{#each yTicks as tick (tick.t)}
			<div class="absolute inset-x-0 h-px bg-divider" style:top="{tick.top}%"></div>
		{/each}
		{#if !ws.page.layout || (active && onScreen)}
			<canvas
				class={[
					'absolute inset-0 size-full transition-opacity duration-100 ease-out',
					active && ws.focus != null && 'opacity-16'
				]}
				bind:this={base}
			></canvas>
			<canvas
				class="absolute inset-0 size-full cursor-crosshair touch-none"
				bind:this={overlay}
				{onpointermove}
				{onpointerleave}
				{onpointerdown}
				{onpointerup}
				{onpointercancel}
				{ondblclick}
				aria-label={t('charts.plotLabel', { title: view.title, runs })}
			></canvas>
		{/if}
		{#if active && element && surface !== 'editor'}
			<PlotPins {element} place={placePin} where={pinWhere} />
		{/if}
		{#if !series.length}
			<div
				class="pointer-events-none absolute inset-0 grid place-items-center text-body text-faint"
			>
				{#if curves === 'loading'}
					{#if slow}
						<span class="flex items-center gap-1.5" role="status">
							<!-- Spun only on screen: dozens of panels can wait below the fold, and each
						     spinning icon keeps the browser repainting for as long as the page is open. -->
							{#if active && onScreen}<Icon
									name="loader-circle"
									size="sm"
									class="animate-spin"
								/>{/if}
							{t('charts.loading')}
						</span>
					{/if}
				{:else if curves === 'failed'}
					{t('charts.loadFailed')}
				{:else}
					{t('charts.noRunsPlotted')}
				{/if}
			</div>
		{/if}
	</div>
	<div
		class="absolute right-1.5 left-(--gutter) h-[18px]"
		style:bottom="{surface === 'grid' ? 14 : 16}px"
		aria-hidden="true"
	>
		{#each xTicks as tick (tick.t)}
			<span class="absolute -translate-x-1/2 whitespace-nowrap" style:left="{tick.left}%"
				>{tick.label}</span
			>
		{/each}
	</div>
	<!-- The x axis' name, at its right end under the ticks, as W&B puts it. -->
	<span
		class={[
			'absolute right-1.5 bottom-0 left-(--gutter) truncate text-right',
			'text-micro',
			surface === 'grid' && 'leading-[14px]',
			config.xLabel ? 'text-foreground/80' : 'text-faint'
		]}
		{@attach hint(xLabel)}>{xLabel}</span
	>
	{#if tip}
		<!-- Remounted when it starts or stops floating: it moves between the document's end and
		     here. -->
		{#key tip.float}
			<PlotTooltip {tip} compact={surface === 'grid'} />
		{/key}
	{/if}
</div>
