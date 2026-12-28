<script lang="ts">
	import type { ComponentProps } from 'svelte';
	import ObjectBrowser from '#lib/components/storage/ObjectBrowser.svelte';
	import PaletteHarness from './PaletteHarness.svelte';

	// For specs: a bucket's listing under the app's ⌘K, so its rows can be found there.
	let props: ComponentProps<typeof ObjectBrowser> = $props();
</script>

<PaletteHarness org={props.org}>
	<ObjectBrowser {...props} />
</PaletteHarness>
