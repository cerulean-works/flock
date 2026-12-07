<script lang="ts">
	import { StatTile } from '@cerulean-works/ui';
	import type { ClusterGlance } from '#lib/home/cluster.ts';

	interface Props {
		cluster: ClusterGlance | null;
		/** Configured, but it didn't answer. */
		down?: boolean;
		/** Its place in Home's arrival. */
		index?: number;
	}

	let { cluster, down = false, index }: Props = $props();

	/** GPUs held past capacity (the queue's oversubscription), else 0. */
	const over = $derived(cluster?.capacity ? Math.max(0, cluster.allocated - cluster.capacity) : 0);
</script>

<!-- GPUs the clusters' running jobs hold, the queue behind them. Opens Canopy's Slurm page. -->
{#if cluster}
	<StatTile
		arrive={index}
		title="Cluster"
		value={cluster.allocated}
		total={cluster.capacity || undefined}
		unit="{over ? `${over} over capacity` : 'GPUs in use'} · {cluster.pending} queued"
		meter={cluster.capacity ? cluster.allocated / cluster.capacity : undefined}
		tone={over ? 'warn' : 'default'}
		href={cluster.href}
	/>
{:else if down}
	<StatTile arrive={index} title="Cluster" value={null} failed="Cluster not reachable" />
{:else}
	<!-- No Canopy configured: the cell stays, faded, saying so. -->
	<StatTile
		arrive={index}
		title="Cluster"
		value={null}
		unit="No cluster connected"
		class="opacity-45"
	/>
{/if}
