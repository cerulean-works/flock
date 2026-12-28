<script lang="ts">
	import { Button, Icon, Picker, type PickerItem } from '@cerulean-works/ui';
	import { SYSTEM_X_AXES, X_AXES, axisChoiceLabel } from '#lib/chart/axes.ts';
	import { t } from '#lib/i18n/index.ts';
	import type { MetricStream } from '#lib/types.ts';
	import { getWorkspace } from '#lib/workspace/workspace.svelte.ts';

	/**
	 * W&B's x-axis picker: Step, the times, or any logged metric, searchable. With `inherit`,
	 * its first option follows the workspace (a null value).
	 */
	interface Props {
		value: string | null;
		onchange: (value: string | null) => void;
		/** System metrics can only go on time axes. */
		stream?: MetricStream;
		/** Label of the option that follows the workspace; none without it. */
		inherit?: string;
		class?: string;
	}

	let { value, onchange, stream = 'history', inherit, class: className }: Props = $props();

	const ws = getWorkspace();

	/** The row that follows the workspace: the picker's values are strings, no metric has this one. */
	const INHERIT = '\0';

	const items = $derived.by((): PickerItem[] => {
		const out: PickerItem[] = [];
		if (inherit) out.push({ value: INHERIT, label: inherit });
		for (const a of X_AXES)
			if (stream === 'history' || SYSTEM_X_AXES.includes(a.value))
				out.push({ value: a.value, label: a.label, keywords: [a.value] });
		if (stream === 'history') {
			const taken = new Set(out.flatMap((o) => [o.value, o.label]));
			for (const m of ws.meta.metrics)
				if (m.stream === 'history' && !taken.has(m.key))
					out.push({ value: m.key, label: m.key, detail: t('charts.metricDetail') });
		}
		return out;
	});
</script>

<Picker
	value={value ?? (inherit ? INHERIT : null)}
	{items}
	label={t('charts.xAxis')}
	placeholder={t('charts.xAxisSearch')}
	onchange={(next) => {
		const picked = next === INHERIT ? null : next;
		if (picked !== value) onchange(picked);
	}}
>
	{#snippet trigger({ props })}
		<Button {...props} class={['w-full justify-between font-normal', className]}>
			<span class="min-w-0 flex-1 truncate text-left">
				{value == null ? (inherit ?? '') : axisChoiceLabel(value)}
			</span>
			<Icon name="chevron-down" size="sm" class="text-muted-foreground" />
		</Button>
	{/snippet}
</Picker>
