<script lang="ts">
	interface Props {
		/** The first and last rows shown, from 1. */
		from: number;
		to: number;
	}

	let { from, to }: Props = $props();

	const fmt = (n: number) => n.toLocaleString('en-US');
</script>

<!-- Against its "of N", with no room kept for a wider range: in a pill that reads as a gap. -->
<span>{fmt(from)}–{fmt(to)}</span>
