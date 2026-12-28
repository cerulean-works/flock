<script lang="ts">
	import { StatTile } from '@cerulean-works/ui';
	import { credits as fmt, type Credits } from '#lib/home/credits.ts';
	import { t } from '#lib/i18n/index.ts';

	interface Props {
		credits: Credits | null;
		/** Configured, but it didn't answer. */
		down?: boolean;
	}

	let { credits, down = false }: Props = $props();

	/** The share of the grant still left: the bar reads as the number above it. */
	const left = $derived(
		credits && credits.granted > 0 ? Math.min(1, Math.max(0, credits.balance) / credits.granted) : 0
	);
</script>

<!-- As Canopy's Burn reads the NCHC wallet: what's left, and a bar as long as what's left
     (amber once a fifth is left, red once it's gone). Opens Canopy's Burn page. -->
{#if credits}
	<StatTile
		title={t('home.credits')}
		value={fmt(credits.balance)}
		unit="NTD"
		meter={left}
		tone={left <= 0 ? 'failed' : left <= 0.2 ? 'warn' : 'default'}
		href={credits.url}
	/>
{:else}
	<StatTile title={t('home.credits')} value={null} failed={down && t('home.creditsDown')} />
{/if}
