<script lang="ts">
	import { StateMark } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';

	/** Whether a group page's live stream is connected (D228). */
	let { connection }: { connection: 'connecting' | 'live' | 'offline' } = $props();

	const state = $derived(
		connection === 'live' ? 'finished' : connection === 'offline' ? 'preempting' : 'idle'
	);
	const label = $derived(
		connection === 'live'
			? t('groups.live')
			: connection === 'offline'
				? t('groups.reconnecting')
				: t('groups.connecting')
	);
</script>

<!-- Just the dot on phones; it carries the words as its hint. -->
<span class="connection flex items-center" role="status">
	<StateMark {state} {label} dot class="sm:hidden" />
	<StateMark {state} {label} class="text-small text-muted-foreground max-sm:hidden" />
</span>
