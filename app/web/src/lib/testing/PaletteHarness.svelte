<script lang="ts">
	import {
		CommandPalette,
		Keymap,
		PaletteController,
		setKeymap,
		setPalette
	} from '@cerulean-works/ui';
	import { untrack } from 'svelte';
	import { goto } from '$app/navigation';
	import { places } from '#lib/keys/registry.ts';
	import { shellSources } from '#lib/palette/shell.svelte.ts';

	// For specs: ⌘K's palette with the app's rows, set up as the app layout does, open from the
	// start. A spec mounts it once with its org, so the places are read once.
	let { org, s3 = false }: { org: string; s3?: boolean } = $props();

	const keymap = setKeymap(
		new Keymap({
			// eslint-disable-next-line svelte/no-navigation-without-resolve -- built with resolve()
			navigate: (href) => void goto(href),
			places: untrack(() => places(org, s3))
		})
	);
	const palette = setPalette(new PaletteController({ navigate: (href) => keymap.navigate(href) }));
	$effect(() => shellSources(palette, keymap));
	palette.show();
</script>

<CommandPalette />
