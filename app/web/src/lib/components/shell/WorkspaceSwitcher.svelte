<script lang="ts">
	import { Avatar, DropdownMenu, Icon, cn, hint } from '@cerulean-works/ui';
	import { tick } from 'svelte';
	import { enhance } from '$app/forms';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import { datasetsHref } from '#lib/datasets.ts';
	import { t } from '#lib/i18n/index.ts';
	import { modelsHref } from '#lib/models.ts';
	import { storageHref } from '#lib/storage.ts';
	import type { OrgEntry } from '#lib/types.ts';
	import { orgHref } from '#lib/workspace/url.ts';
	import OrgMark from './OrgMark.svelte';

	interface Props {
		/** The organization in view, by ID; null for none, or one the viewer isn't in. */
		org: string | null;
		orgs: OrgEntry[];
		/** Where switching lands: this page (home, account) or the org's own runs. */
		stay: boolean;
		/** Just the picture, for the collapsed sidebar's rail. */
		compact?: boolean;
	}

	let { org, orgs, stay, compact = false }: Props = $props();

	// Shown only to someone signed in.
	const me = $derived(page.data.shell!.me!);
	const session = $derived(!!page.data.user);
	const current = $derived(orgs.find((o) => o.name === org));
	// What people call it; its ID only shows in URLs and settings.
	const label = $derived(org ? (current?.display_name ?? org) : null);

	// Menu rows lead with a 24px-wide slot and an 8px gap, so marks, avatars and icons share a column
	// and every label starts at the same place.
	const ROW = 'gap-2';
	const SLOT = 'grid w-6 flex-none place-items-center';
	// A row led by an icon the item draws itself (14px): centred in the same 24px slot.
	const LINK = 'gap-2 [&>svg]:mx-[5px]';

	let form = $state<HTMLFormElement>();
	let signOut = $state<HTMLFormElement>();
	let target = $state('');
	const storage = $derived(!!page.route.id?.startsWith('/(app)/storage/'));
	const datasets = $derived(!!page.route.id?.startsWith('/(app)/datasets/'));
	const models = $derived(!!page.route.id?.startsWith('/(app)/models/'));

	async function choose(name: string) {
		if (name === org) return;
		target = name;
		await tick(); // the hidden field has the name before the form is read
		form?.requestSubmit();
	}
</script>

<!-- The organization, and who is signed in: switching, its settings, and the account. -->
<DropdownMenu.Root>
	<!-- A ghost button made a card: two lines beside the marks, or the marks alone on the rail. -->
	<DropdownMenu.Trigger
		variant="ghost"
		class={cn(
			'group h-auto justify-start gap-3 rounded-lg text-left font-normal hover:bg-sidebar-accent aria-expanded:bg-sidebar-accent',
			compact ? 'p-1.5' : 'w-full px-2 py-2'
		)}
		aria-label={t('shell.signedInAs', { org: label, name: me.name })}
		{@attach hint(compact ? t('shell.signedInAs', { org: label, name: me.name }) : undefined)}
	>
		<span class="relative flex-none">
			{#if label}
				<OrgMark name={label} src={current?.avatar_url} />
				<!-- Who is signed in: a badge on the organization's corner, ringed in the
				     background so it reads as separate from the mark. -->
				<Avatar
					name={me.name}
					src={me.avatar_url}
					size="xs"
					decorative
					class="absolute -right-1.5 -bottom-1.5 ring-2 ring-sidebar group-hover:ring-sidebar-accent group-aria-expanded:ring-sidebar-accent"
				/>
			{:else}
				<Avatar name={me.name} src={me.avatar_url} size="md" decorative />
			{/if}
		</span>
		{#if !compact}
			<span class="grid min-w-0 flex-1 leading-tight">
				<span class="truncate font-medium">{label ?? me.name}</span>
				<span class="truncate text-small text-muted-foreground">
					{label ? me.name : orgs.length ? me.email : t('shell.noOrganization')}
				</span>
			</span>
			<Icon name="chevrons-up-down" class="flex-none text-muted-foreground" />
		{/if}
	</DropdownMenu.Trigger>
	<DropdownMenu.Content
		side={compact ? 'right' : 'top'}
		align={compact ? 'end' : 'start'}
		class={compact ? 'w-64' : 'w-(--bits-dropdown-menu-anchor-width) min-w-60'}
	>
		{#if orgs.length}
			<DropdownMenu.Group>
				<DropdownMenu.GroupHeading class="text-small font-normal text-muted-foreground">
					{t('common.organizations')}
				</DropdownMenu.GroupHeading>
				{#each orgs as o (o.name)}
					<DropdownMenu.Item onSelect={() => choose(o.name)} {@attach hint(o.name)}>
						<span class={['flex items-center', ROW]}>
							<span class={SLOT}>
								<OrgMark name={o.display_name} src={o.avatar_url} class="size-5 text-micro" />
							</span>
							<span class="min-w-0 flex-1 truncate">{o.display_name}</span>
							{#if o.name === org}<Icon name="check" class="text-muted-foreground" />{/if}
						</span>
					</DropdownMenu.Item>
				{/each}
				{#if org}
					<DropdownMenu.Item href={orgHref(org)} icon="settings" class={LINK}>
						{t('common.settings')}
					</DropdownMenu.Item>
				{/if}
			</DropdownMenu.Group>
			<DropdownMenu.Separator />
		{/if}
		<DropdownMenu.Group>
			<DropdownMenu.GroupHeading class={['flex items-center font-normal', ROW]}>
				<span class={SLOT}>
					<Avatar name={me.name} src={me.avatar_url} decorative />
				</span>
				<span class="grid min-w-0 leading-tight">
					<span class="truncate font-medium text-foreground">{me.name}</span>
					<span class="truncate text-small text-muted-foreground">{me.email}</span>
				</span>
			</DropdownMenu.GroupHeading>
			<DropdownMenu.Item href={resolve('/(app)/account')} icon="key-round" class={LINK}>
				{t('shell.accountAndKeys')}
			</DropdownMenu.Item>
			{#if me.is_superadmin}
				<DropdownMenu.Item href={resolve('/(app)/admin')} icon="shield" class={LINK}>
					{t('shell.superAdmin')}
				</DropdownMenu.Item>
			{/if}
			{#if session}
				<DropdownMenu.Item icon="log-out" class={LINK} onSelect={() => signOut?.requestSubmit()}>
					{t('shell.signOut')}
				</DropdownMenu.Item>
			{/if}
		</DropdownMenu.Group>
	</DropdownMenu.Content>
</DropdownMenu.Root>

<form method="POST" action="{resolve('/(app)')}?/workspace" bind:this={form} use:enhance hidden>
	<input type="hidden" name="org" value={target} />
	<!-- Storage goes to the other org's buckets, Datasets to its datasets, Models to its models;
	     other org pages to its runs. -->
	<input
		type="hidden"
		name="next"
		value={storage && target
			? storageHref(target)
			: datasets && target
				? datasetsHref(target)
				: models && target
					? modelsHref(target)
					: stay
						? page.url.pathname + page.url.search
						: ''}
	/>
</form>
<form method="POST" action="/logout" bind:this={signOut} hidden></form>
