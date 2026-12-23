<script lang="ts">
	import { Icon, hint } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';

	/**
	 * Where a dataset came from, as an icon after its name: a blend or a fork, the icons their
	 * actions use. The word is in its hint and for screen readers.
	 */
	let { origin }: { origin: 'fork' | 'blend' } = $props();

	const label = $derived(origin === 'blend' ? t('datasets.blend') : t('datasets.fork'));
</script>

<span class="grid size-4 flex-none place-items-center text-muted-foreground" {@attach hint(label)}>
	<Icon name={origin === 'blend' ? 'blend' : 'git-fork'} size="sm" />
	<span class="sr-only">{label}</span>
</span>
