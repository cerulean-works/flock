<script lang="ts">
	import { StateMark } from '@cerulean-works/ui';

	/** Whether a group page's live stream is connected (D228). */
	let { connection }: { connection: 'connecting' | 'live' | 'offline' } = $props();

	const state = $derived(
		connection === 'live' ? 'finished' : connection === 'offline' ? 'preempting' : 'idle'
	);
	const label = $derived(
		connection === 'live' ? 'Live' : connection === 'offline' ? 'Reconnecting…' : 'Connecting…'
	);
</script>

<!-- Just the dot on phones; it carries the words as its hint. -->
<span class="connection flex items-center" role="status">
	<StateMark {state} {label} dot class="sm:hidden" />
	<StateMark {state} {label} class="text-small text-muted-foreground max-sm:hidden" />
</span>
