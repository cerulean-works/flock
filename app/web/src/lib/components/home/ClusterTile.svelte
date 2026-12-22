<script lang="ts">
	import { StatTile } from '@cerulean-works/ui';
	import type { ClusterGlance } from '#lib/home/cluster.ts';

	interface Props {
		cluster: ClusterGlance | null;
		/** Configured, but it didn't answer. */
		down?: boolean;
	}

	let { cluster, down = false }: Props = $props();

	/** GPUs held past capacity (the queue's oversubscription), else 0. */
	const over = $derived(cluster?.capacity ? Math.max(0, cluster.allocated - cluster.capacity) : 0);
</script>

<!-- GPUs the clusters' running jobs hold, the queue behind them. Opens Canopy's Slurm page. -->
{#if cluster}
	<StatTile
		title="Cluster"
		value={cluster.allocated}
		total={cluster.capacity || undefined}
		unit="{over ? `${over} over capacity` : 'GPUs in use'} · {cluster.pending} queued"
		meter={cluster.capacity ? cluster.allocated / cluster.capacity : undefined}
		tone={over ? 'warn' : 'default'}
		href={cluster.href}
	/>
{:else if down}
	<StatTile title="Cluster" value={null} failed="Cluster not reachable" />
{:else}
	<!-- No Canopy configured: the cell stays, faded, saying so. -->
	<StatTile title="Cluster" value={null} unit="No cluster connected" class="opacity-45" />
{/if}
