<script lang="ts">
	import {
		Button,
		Dialog,
		Icon,
		Input,
		Label,
		Select,
		Slider,
		Switch,
		hint
	} from '@cerulean-works/ui';
	import { untrack } from 'svelte';
	import { SYSTEM_X_AXES, axisChoiceLabel, resolveAxis, type AxisKind } from '#lib/chart/axes.ts';
	import {
		CUSTOM_SECTION,
		LINE_WIDTH_MAX,
		LINE_WIDTH_MIN,
		sectionLabel
	} from '#lib/workspace/layout.ts';
	import {
		configOf,
		draftOf,
		FORECAST_TIMES,
		resolvePanel,
		type ForecastBy,
		type PanelDraft,
		type Tristate
	} from '#lib/workspace/panels.ts';
	import { NEW_PANEL, getWorkspace, metricColor } from '#lib/workspace/workspace.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import type { PanelDef } from '#lib/types.ts';
	import Autocomplete, { type AutocompleteOption } from './Autocomplete.svelte';
	import LinePlot from './LinePlot.svelte';
	import PanelLegend from './PanelLegend.svelte';
	import SmoothingPicker from './SmoothingPicker.svelte';
	import XAxisPicker from './XAxisPicker.svelte';

	/**
	 * W&B's "Edit panel": the panel's settings beside a live preview of it. Edits show in the
	 * preview only; Apply keeps them for this project in this browser, Cancel drops them. Opened
	 * on `NEW_PANEL`, it sets up a new line plot, which Create adds.
	 */

	const ws = getWorkspace();

	/** A new line plot: of logged metrics, with none picked yet. */
	const NEW_DEF: PanelDef = {
		id: NEW_PANEL,
		title: '',
		section: CUSTOM_SECTION,
		stream: 'history',
		format: 'num',
		metrics: []
	};

	const creating = $derived(ws.editing === NEW_PANEL);
	const panel = $derived(ws.editing == null || creating ? -1 : ws.findPanel(ws.editing));
	const def = $derived(creating ? NEW_DEF : panel === -1 ? null : ws.panelDefs[panel]);
	/** The panel's own metric keys, which a draft plotting just those leaves unset. */
	const own = $derived(def ? def.metrics.map((m) => ws.meta.metrics[m].key) : []);

	// Closes here first; `ws.editing` is cleared once the closing animation is over, so the
	// dialog keeps its content while it fades.
	let open = $derived(def != null);

	// The form, filled when the editor opens. Untracked, so live updates and other tabs don't
	// overwrite what is being typed; replaced (never mutated) as it's edited.
	let draft = $derived.by((): PanelDraft | null => {
		const p = panel;
		if (creating) return draftOf({}, []);
		return p === -1
			? null
			: untrack(() => draftOf(ws.panelConfig(p), own, ws.axisOf(ws.panels[p]).id));
	});

	function set<K extends keyof PanelDraft>(key: K, value: PanelDraft[K]) {
		if (draft) draft = { ...draft, [key]: value };
	}

	/** The x axis the draft plots on; its x bounds are in its units. */
	const axis = $derived.by(() => {
		if (!def || !draft) return null;
		const first = def.stream === 'history' ? draft.metrics[0] : undefined;
		const step = first ? ws.stepMetric(first) : null;
		return resolveAxis(draft.xAxis ?? ws.xAxis, def.stream, step);
	});
	const UNITS: Record<AxisKind, string> = {
		step: t('charts.unitSteps'),
		number: '',
		duration: t('charts.unitSeconds'),
		time: t('charts.unitEpoch')
	};

	/** What following the workspace means for this panel. */
	const workspaceAxis = $derived(
		def?.stream === 'system' && !SYSTEM_X_AXES.includes(ws.xAxis)
			? axisChoiceLabel('_runtime')
			: axisChoiceLabel(ws.xAxis)
	);

	/** The choices of how a forecast's end is given; an x value is named after the axis. */
	const FORECAST_BY = $derived<Record<ForecastBy, string>>({
		times: t('charts.forecastTimes'),
		step: axis?.kind === 'step' || !axis ? t('charts.axisStep') : axis.label
	});

	/** The number typed means something else now, so it starts over. */
	function setForecastBy(by: ForecastBy) {
		if (draft && draft.forecastBy !== by)
			draft = {
				...draft,
				forecastBy: by,
				forecastTo: by === 'times' ? String(FORECAST_TIMES) : ''
			};
	}

	/** Another x axis, whose units the x bounds typed so far aren't in. */
	function setAxis(v: string | null) {
		if (draft) draft = { ...draft, xAxis: v, xMin: '', xMax: '' };
	}

	const result = $derived(
		draft && def && axis ? configOf(draft, { title: def.title, metrics: own }, axis.id) : null
	);
	const errors = $derived(result?.errors ?? {});
	const valid = $derived(!!result && !Object.keys(result.errors).length);
	/** The panel as the draft would draw it. */
	const preview = $derived(
		def && result
			? resolvePanel(def, result.config, ws.meta.metrics, (s, k) => ws.metricOf(s, k))
			: null
	);
	/** The title it gets without one set: its own, or its metrics' names. */
	const autoTitle = $derived(
		def && result
			? resolvePanel(def, { ...result.config, title: undefined }, ws.meta.metrics, (s, k) =>
					ws.metricOf(s, k)
				).title
			: ''
	);
	const zoomed = $derived(panel !== -1 && !!axis && ws.zoomOf(panel, axis.id) != null);

	/** Metrics the panel can plot: those of its stream, so they share its x axis. */
	const options = $derived.by((): AutocompleteOption[] => {
		if (!def || !draft) return [];
		const picked = draft.metrics;
		return ws.meta.metrics
			.filter((m) => m.stream === def.stream && !picked.includes(m.key))
			.map((m) => ({ value: m.key, hint: m.label !== m.key ? m.label : undefined }));
	});
	let adding = $state('');

	function addMetric(key: string) {
		if (!draft || draft.metrics.includes(key) || ws.metricOf(def!.stream, key) === undefined)
			return;
		set('metrics', [...draft.metrics, key]);
		adding = '';
	}

	const labelOf = (key: string) => {
		const m = def ? ws.metricOf(def.stream, key) : undefined;
		return m === undefined ? key : ws.meta.metrics[m].label;
	};

	function apply() {
		if (!valid || !result) return;
		const { config } = result;
		if (creating && config.metrics) ws.addPanel({ ...config, metrics: config.metrics });
		else ws.setPanelConfig(panel, config);
		open = false;
	}

	/** Back to the defaults; an added panel keeps its metrics, which it has no defaults for. */
	function reset() {
		draft = draftOf(ws.isCustom(panel) || creating ? { metrics: draft?.metrics } : {}, own);
	}

	const defaultIs = (on: boolean) => t(on ? 'charts.defaultOn' : 'charts.defaultOff');
	const TRI: Record<Exclude<Tristate, 'inherit'>, string> = {
		on: t('charts.on'),
		off: t('charts.off')
	};
	const LEGEND: Record<Tristate, string> = {
		inherit: t('charts.auto'),
		on: t('common.show'),
		off: t('common.hide')
	};
</script>

{#snippet tristate(
	id: string,
	label: string,
	value: Tristate,
	inherit: string,
	onchange: (v: Tristate) => void
)}
	<div class="flex items-center justify-between gap-4">
		<Label for={id}>{label}</Label>
		<Select.Root type="single" {value} onValueChange={(v) => onchange(v as Tristate)}>
			<Select.Trigger {id} size="sm" class="w-40">
				{value === 'inherit' ? inherit : TRI[value]}
			</Select.Trigger>
			<Select.Content>
				<Select.Item value="inherit">{inherit}</Select.Item>
				<Select.Item value="on">{TRI.on}</Select.Item>
				<Select.Item value="off">{TRI.off}</Select.Item>
			</Select.Content>
		</Select.Root>
	</div>
{/snippet}

{#snippet range(
	axis: 'x' | 'y',
	min: string,
	max: string,
	unit: string,
	onmin: (v: string) => void,
	onmax: (v: string) => void
)}
	{@const minError = errors[`${axis}Min`]}
	{@const maxError = errors[`${axis}Max`]}
	{@const name = axis.toUpperCase()}
	<div class="grid gap-2">
		<Label for="panel-{axis}-min"
			>{unit
				? t('charts.axisRangeIn', { axis: name, unit })
				: t('charts.axisRange', { axis: name })}</Label
		>
		<div class="grid grid-cols-2 gap-2">
			<Input
				id="panel-{axis}-min"
				value={min}
				placeholder={t('charts.minAuto')}
				inputmode="decimal"
				autocomplete="off"
				aria-label={t('charts.axisMin', { axis: name })}
				aria-invalid={!!minError}
				oninput={(e) => onmin(e.currentTarget.value)}
			/>
			<Input
				value={max}
				placeholder={t('charts.maxAuto')}
				inputmode="decimal"
				autocomplete="off"
				aria-label={t('charts.axisMax', { axis: name })}
				aria-invalid={!!maxError}
				oninput={(e) => onmax(e.currentTarget.value)}
			/>
		</div>
		{#if minError || maxError}
			<p class="text-small text-destructive">{minError ?? maxError}</p>
		{/if}
	</div>
{/snippet}

<Dialog.Root
	bind:open
	onOpenChangeComplete={(o) => {
		if (!o) ws.editing = null;
	}}
>
	<Dialog.Content
		class="flex h-[min(760px,calc(100dvh-2rem))] flex-col gap-0 p-0 sm:max-w-[min(1180px,calc(100%-2rem))]"
	>
		{#if def && draft && preview && axis}
			<Dialog.Header class="border-b border-divider px-5 pt-4 pb-3.5">
				<Dialog.Title>{t(creating ? 'charts.addPanel' : 'charts.editPanel')}</Dialog.Title>
				<Dialog.Description class="truncate">
					{sectionLabel(def.section)}{#if preview.title}<Icon
							name="chevron-right"
							size="sm"
							class="mx-1 inline align-[-2px] text-faint"
						/>{preview.title}{/if}
				</Dialog.Description>
			</Dialog.Header>
			<div class="flex min-h-0 flex-1 max-md:flex-col">
				<!-- The preview: the panel as it would be, with the workspace's runs. -->
				<section
					class="flex min-h-72 min-w-0 flex-1 flex-col gap-3 px-5 pt-4 pb-3"
					aria-label={t('charts.preview')}
				>
					<div class="flex min-h-8 items-center gap-2">
						<h3 class="min-w-0 flex-1 truncate font-medium" {@attach hint(preview.title)}>
							<span class="font-normal text-muted-foreground"
								>{preview.title.slice(0, preview.prefix)}</span
							>{preview.title.slice(preview.prefix)}
						</h3>
						{#if zoomed}
							<Button variant="link" size="xs" onclick={() => ws.setZoom(panel, null)}>
								{t('charts.resetZoom')}
							</Button>
						{/if}
					</div>
					<PanelLegend view={preview} />
					<div class="min-h-0 flex-1">
						<LinePlot {panel} view={preview} surface="editor" active={open} />
					</div>
				</section>
				<aside
					class="flex w-[380px] flex-none flex-col border-l border-divider max-md:w-full max-md:border-t max-md:border-l-0"
					aria-label={t('common.settings')}
				>
					<div class="min-h-0 flex-1 overflow-y-auto px-5 pt-4 pb-6">
						<div
							class="grid gap-6 [&>section+section]:border-t [&>section+section]:border-divider [&>section+section]:pt-6"
						>
							<section class="grid gap-5" aria-labelledby="panel-data">
								<h3 id="panel-data" class="text-small font-medium text-muted-foreground">
									{t('charts.data')}
								</h3>
								<div class="grid gap-2">
									<Label
										for="panel-add-metric"
										class="w-fit"
										{@attach hint(
											t(
												def.stream === 'system'
													? 'charts.metricsHelpSystem'
													: 'charts.metricsHelpLogged'
											)
										)}>{t('charts.metrics')}</Label
									>
									<ul class="flex flex-wrap gap-1.5" aria-label={t('charts.metricsPlotted')}>
										{#each draft.metrics as key, k (key)}
											<li
												class="flex h-7 max-w-full min-w-0 items-center gap-1.5 rounded-md bg-muted pr-0.5 pl-2 text-body"
												{@attach hint(key)}
											>
												<span
													class="h-0.5 w-3 flex-none rounded-full"
													style:background={ws.byMetric(preview)
														? metricColor(k)
														: 'var(--muted-foreground)'}
												></span>
												<span class="truncate">{labelOf(key)}</span>
												<Button
													variant="ghost"
													size="icon-xs"
													aria-label={t('charts.removeMetric', { name: labelOf(key) })}
													onclick={() =>
														set(
															'metrics',
															draft!.metrics.filter((m) => m !== key)
														)}
													icon="x"
												/>
											</li>
										{/each}
									</ul>
									<Autocomplete
										bind:value={adding}
										{options}
										mono
										placeholder={t('charts.addMetric')}
										aria-label={t('charts.addMetric')}
										onPick={(o) => addMetric(o.value)}
									/>
									{#if errors.metrics}
										<p class="text-small text-destructive">{errors.metrics}</p>
									{/if}
								</div>
								<div class="grid gap-2">
									<Label
										class="w-fit"
										{@attach hint(def.stream === 'system' ? t('charts.xAxisSystem') : undefined)}
										>{t('charts.xAxis')}</Label
									>
									<XAxisPicker
										value={draft.xAxis}
										stream={def.stream}
										inherit={t('charts.defaultIs', { value: workspaceAxis })}
										onchange={setAxis}
									/>
								</div>
								{@render range(
									'x',
									draft.xMin,
									draft.xMax,
									UNITS[axis.kind],
									(v) => set('xMin', v),
									(v) => set('xMax', v)
								)}
								{@render range(
									'y',
									draft.yMin,
									draft.yMax,
									'',
									(v) => set('yMin', v),
									(v) => set('yMax', v)
								)}
								{@render tristate(
									'panel-outliers',
									t('charts.ignoreOutliers'),
									draft.ignoreOutliers,
									defaultIs(ws.ignoreOutliers),
									(v) => set('ignoreOutliers', v)
								)}
							</section>

							<section class="grid gap-5" aria-labelledby="panel-smoothing-heading">
								<h3
									id="panel-smoothing-heading"
									class="text-small font-medium text-muted-foreground"
								>
									{t('charts.smoothing')}
								</h3>
								<SmoothingPicker
									id="panel-smoothing"
									value={draft.smoothing}
									inherit={ws.smoothing}
									onchange={(v) => set('smoothing', v)}
								/>
								{@render tristate(
									'panel-original',
									t('charts.showOriginal'),
									draft.showOriginal,
									defaultIs(ws.showOriginal),
									(v) => set('showOriginal', v)
								)}
							</section>

							{#if def.stream === 'history'}
								<section class="grid gap-5" aria-labelledby="panel-forecast-heading">
									<h3
										id="panel-forecast-heading"
										class="text-small font-medium text-muted-foreground"
									>
										{t('charts.forecast')}
									</h3>
									{@render tristate(
										'panel-forecast',
										t('charts.forecast'),
										draft.forecast,
										defaultIs(ws.forecast),
										(v) => set('forecast', v)
									)}
									<div class="grid gap-2">
										<Label for="panel-forecast-to">{t('charts.forecastTo')}</Label>
										<div class="flex gap-2">
											<Select.Root
												type="single"
												value={draft.forecastBy}
												onValueChange={(v) => setForecastBy(v as ForecastBy)}
											>
												<Select.Trigger
													size="sm"
													class="min-w-0 flex-1"
													aria-label={t('charts.forecastEnd')}
												>
													{FORECAST_BY[draft.forecastBy]}
												</Select.Trigger>
												<Select.Content>
													<Select.Item value="times">{FORECAST_BY.times}</Select.Item>
													<Select.Item value="step">{FORECAST_BY.step}</Select.Item>
												</Select.Content>
											</Select.Root>
											<Input
												id="panel-forecast-to"
												type="number"
												class="w-28 flex-none"
												value={draft.forecastTo}
												min={draft.forecastBy === 'times' ? 1 : 0}
												step={draft.forecastBy === 'times' ? 0.5 : 'any'}
												autocomplete="off"
												aria-invalid={!!errors.forecastTo}
												oninput={(e) => set('forecastTo', e.currentTarget.value)}
											/>
										</div>
										{#if errors.forecastTo}
											<p class="text-small text-destructive">{errors.forecastTo}</p>
										{/if}
									</div>
								</section>
							{/if}

							<section class="grid gap-5" aria-labelledby="panel-display">
								<h3 id="panel-display" class="text-small font-medium text-muted-foreground">
									{t('charts.display')}
								</h3>
								<div class="grid gap-2">
									<Label for="panel-title">{t('charts.chartTitle')}</Label>
									<Input
										id="panel-title"
										value={draft.title}
										placeholder={autoTitle}
										autocomplete="off"
										oninput={(e) => set('title', e.currentTarget.value)}
									/>
								</div>
								<div class="grid gap-2">
									<Label for="panel-x-label">{t('charts.xAxisLabel')}</Label>
									<Input
										id="panel-x-label"
										value={draft.xLabel}
										placeholder={axis.label}
										autocomplete="off"
										oninput={(e) => set('xLabel', e.currentTarget.value)}
									/>
								</div>
								<div class="grid gap-2">
									<Label for="panel-y-label">{t('charts.yAxisLabel')}</Label>
									<Input
										id="panel-y-label"
										value={draft.yLabel}
										placeholder={t('common.none')}
										autocomplete="off"
										oninput={(e) => set('yLabel', e.currentTarget.value)}
									/>
								</div>

								<div class="flex items-center justify-between gap-4">
									<Label for="panel-legend">{t('charts.legend')}</Label>
									<Select.Root
										type="single"
										value={draft.legend}
										onValueChange={(v) => set('legend', v as Tristate)}
									>
										<Select.Trigger id="panel-legend" size="sm" class="w-40">
											{LEGEND[draft.legend]}
										</Select.Trigger>
										<Select.Content>
											<Select.Item value="inherit">{LEGEND.inherit}</Select.Item>
											<Select.Item value="on">{LEGEND.on}</Select.Item>
											<Select.Item value="off">{LEGEND.off}</Select.Item>
										</Select.Content>
									</Select.Root>
								</div>

								<div class="grid gap-3">
									<div class="flex items-center justify-between gap-4">
										<Label>{t('charts.lineWidth')}</Label>
										{#if draft.lineWidth != null}
											<Button variant="link" size="xs" onclick={() => set('lineWidth', null)}>
												{t('charts.defaultWidth')}
											</Button>
										{/if}
									</div>
									<div class="flex items-center gap-3">
										<Slider
											type="single"
											value={draft.lineWidth ?? 1.25}
											onValueChange={(v) => set('lineWidth', v)}
											min={LINE_WIDTH_MIN}
											max={LINE_WIDTH_MAX}
											step={0.25}
											aria-label={t('charts.lineWidth')}
										/>
										<output class="w-9 text-right text-muted-foreground tabular-nums">
											{draft.lineWidth == null ? t('charts.auto') : `${draft.lineWidth}px`}
										</output>
									</div>
								</div>

								<div class="flex items-center justify-between gap-4">
									<Label for="panel-log">{t('charts.logScaleY')}</Label>
									<Switch
										id="panel-log"
										checked={draft.log}
										onCheckedChange={(on) => set('log', on)}
									/>
								</div>
							</section>
						</div>
					</div>
				</aside>
			</div>
			<Dialog.Footer class="m-0 items-center rounded-b-xl sm:justify-between">
				<Button variant="ghost" onclick={reset} icon="rotate-ccw"
					>{t('charts.resetDefaults')}</Button
				>
				<div class="flex flex-col-reverse gap-2 sm:flex-row">
					<Dialog.Close>{t('common.cancel')}</Dialog.Close>
					<Button variant="primary" disabled={!valid} onclick={apply}
						>{creating ? t('common.create') : t('charts.apply')}</Button
					>
				</div>
			</Dialog.Footer>
		{/if}
	</Dialog.Content>
</Dialog.Root>
