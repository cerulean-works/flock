<script lang="ts">
	import { Properties, Property } from '@cerulean-works/ui';
	import { type Trace, words } from '#lib/traces.ts';
	import { dateTime } from '#lib/utils.ts';

	let { trace }: { trace: Trace } = $props();

	/** A field's values over the trace's rows, each once. */
	const values = (name: string) => [
		...new Set(
			[...trace.calls, ...trace.scores]
				.map((row) => row.provenance[name])
				.filter((v) => v !== undefined && v !== null && v !== '')
				.map(String)
		)
	];
	const FIELDS = [
		['Run', 'run'],
		['Seed', 'seed_id'],
		['Writer', 'writer'],
		['Format', 'format'],
		['Domain', 'domain'],
		['Source', 'source'],
		['Kind', 'kind'],
		['Licence', 'licence']
	] as const;
	const total = (key: 'inputTokens' | 'outputTokens') =>
		trace.calls.reduce((sum, call) => sum + (call[key] ?? 0), 0).toLocaleString('en-US');
</script>

<!-- What the trace is of, in the page's properties pane. A field no row has is left out. -->
<Properties label="Trace">
	{#each FIELDS as [label, name] (name)}
		{@const found = values(name)}
		{#if found.length}
			<Property {label}
				><span class="wrap-break-word"
					>{(name === 'domain' ? found.map(words) : found).join(', ')}</span
				></Property
			>
		{/if}
	{/each}
	{#if trace.calls.length}
		<Property label="Tokens">{total('inputTokens')} in, {total('outputTokens')} out</Property>
		<Property label="Started">{dateTime(Date.parse(trace.calls[0].startedAt) / 1000)}</Property>
	{/if}
</Properties>
