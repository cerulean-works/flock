<script lang="ts">
	import { t } from '#lib/i18n/index.ts';

	interface Props {
		org: string;
		/** Where each item lands in the org's global scope. */
		paths: readonly string[];
		/** The folder they land in. */
		folder: string;
	}

	let { org, paths, folder }: Props = $props();
</script>

<!-- A move out of a project into global (D166, D169): the org sees it from then on. -->
<p class="bg-card px-3 py-2.5 text-body" role="status">
	{#if paths.length === 1}
		{t('shell.leavingOne', { path: `${org}/${paths[0]}` })}
	{:else}
		{t('shell.leavingMany', { path: folder ? `${org}/${folder}` : org })}
	{/if}
</p>
