<script lang="ts">
	import { Keymap, SidebarState, setKeymap, setSidebar } from '@cerulean-works/ui';
	import type { ComponentProps } from 'svelte';
	import { untrack } from 'svelte';
	import Sidebar from '#lib/components/shell/Sidebar.svelte';
	import { places } from '#lib/keys/registry.ts';

	// For specs: the app's sidebar with the places and sidebar state the app layout sets. Outside
	// the org the layout lists no places, as here.
	let props: ComponentProps<typeof Sidebar> = $props();

	setKeymap(
		new Keymap({
			navigate: () => {},
			places: untrack(() => places(props.access === 'public' ? null : props.org, !!props.s3))
		})
	);
	setSidebar(new SidebarState());
</script>

<Sidebar {...props} />
