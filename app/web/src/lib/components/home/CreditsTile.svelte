<script lang="ts">
	import { StatTile } from '@cerulean-works/ui';
	import { credits as fmt, type Credits } from '#lib/home/credits.ts';

	interface Props {
		credits: Credits | null;
		/** Configured, but it didn't answer. */
		down?: boolean;
		/** Its place in Home's arrival. */
		index?: number;
	}

	let { credits, down = false, index }: Props = $props();

	/** The share of the grant still left: the bar reads as the number above it. */
	const left = $derived(
		credits && credits.granted > 0 ? Math.min(1, Math.max(0, credits.balance) / credits.granted) : 0
	);
</script>

<!-- As Canopy's Burn reads the NCHC wallet: what's left, and a bar as long as what's left
     (amber once a fifth is left, red once it's gone). Opens Canopy's Burn page. -->
{#if credits}
	<StatTile
		arrive={index}
		title="Credits"
		value={fmt(credits.balance)}
		unit="NTD"
		meter={left}
		tone={left <= 0 ? 'failed' : left <= 0.2 ? 'warn' : 'default'}
		href={credits.url}
	/>
{:else}
	<StatTile arrive={index} title="Credits" value={null} failed={down && 'Credits not reachable'} />
{/if}
