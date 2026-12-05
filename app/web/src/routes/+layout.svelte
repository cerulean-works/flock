<script lang="ts">
	import './layout.css';
	import { onMount } from 'svelte';
	import { refreshAll } from '$app/navigation';
	import touchIcon from '#lib/assets/apple-touch-icon.png';
	import favicon from '#lib/assets/favicon.png';
	import HintLayer from '#lib/components/HintLayer.svelte';
	import NavigationProgress from '#lib/components/NavigationProgress.svelte';
	import { Toaster } from '#lib/components/ui/sonner/index.js';
	import type { LayoutProps } from './$types';

	let { children, data }: LayoutProps = $props();
	onMount(() => {
		const key = 'flock:workspace-account';
		const account = String(data.user?.id ?? 'public');
		const clear = async () => {
			const [{ clearRunPages }, { forgetWorkspaceBytes }] = await Promise.all([
				import('#lib/data/cache.ts'),
				import('#lib/data/workspace-storage.ts')
			]);
			clearRunPages();
			await forgetWorkspaceBytes();
		};
		// A full document navigation follows sign-in and logout. Other open tabs also drop
		// the old account's data and ask the server which parts they may still display.
		const signedOut = document.cookie.split('; ').includes('flock_workspace_signout=1');
		if (signedOut) {
			void clear();
			document.cookie = 'flock_workspace_signout=; path=/; max-age=0; samesite=lax';
		}
		try {
			const previous = localStorage.getItem(key);
			if (!signedOut && previous !== null && previous !== account) void clear();
			localStorage.setItem(key, account);
		} catch {
			/* Browser storage is optional. */
		}
		const changed = (event: StorageEvent) => {
			if (event.key === key && event.newValue !== account) void clear().then(() => refreshAll());
		};
		window.addEventListener('storage', changed);
		return () => window.removeEventListener('storage', changed);
	});
</script>

<svelte:head>
	<!-- /favicon.ico (static) is for browsers and tools that skip the link tags. -->
	<link rel="icon" href="/favicon.ico" sizes="32x32" />
	<link rel="icon" href={favicon} type="image/png" sizes="64x64" />
	<link rel="apple-touch-icon" href={touchIcon} />
</svelte:head>

<NavigationProgress />

{@render children()}

<Toaster position="bottom-right" />
<HintLayer />
