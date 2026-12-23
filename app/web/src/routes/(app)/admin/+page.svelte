<script lang="ts">
	import { Avatar, Button, Chip, Dialog, FormError, hint } from '@cerulean-works/ui';
	import { enhance } from '$app/forms';
	import { page } from '$app/state';
	import OrgMark from '#lib/components/shell/OrgMark.svelte';
	import MetaItem from '#lib/components/MetaItem.svelte';
	import MetaRow from '#lib/components/MetaRow.svelte';
	import OrgIdentityFields from '#lib/components/OrgIdentityFields.svelte';
	import UserMenu from '#lib/components/UserMenu.svelte';
	import WandbImportFields from '#lib/components/WandbImportFields.svelte';
	import { Mutation } from '#lib/data/mutation.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import { dateTime, formText, orgDisplayNameError, orgIdError, relativeTime } from '#lib/utils.ts';
	import { wandbImport } from '#lib/wandb.ts';
	import { entityHref, orgHref } from '#lib/workspace/url.ts';
	import SettingsPage from '#lib/components/SettingsPage.svelte';
	import SettingsSection from '#lib/components/SettingsSection.svelte';
	import { adminSections } from '#lib/settings.ts';
	import { PROVIDER_NAMES } from '#lib/types.ts';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const label = (slug: string) => adminSections().find((s) => s.slug === slug)?.label ?? slug;

	const me = $derived(page.data.shell?.me?.id ?? page.data.user?.id);

	let creating = $state(false);
	let displayName = $state('');
	let orgId = $state('');
	let importing = $state(false);
	const creation = new Mutation({
		validate: (form) => {
			const name = formText(form, 'id');
			const wandb = wandbImport(form, name);
			return (
				orgDisplayNameError(formText(form, 'display_name')) ??
				orgIdError(name) ??
				(wandb && 'error' in wandb ? wandb.error : null)
			);
		},
		success: () => (importing ? t('settings.orgCreatedImporting') : t('settings.orgCreated'))
	});

	// One fixed action column, so the header and every row agree on where the others fall.
	const ORG_GRID =
		'grid grid-cols-[minmax(0,1fr)] sm:grid-cols-[minmax(0,1fr)_88px_88px_96px] items-center gap-x-4';
	// Accounts: who, their organizations, when they joined, and the row's menu.
	const USER_GRID =
		'grid grid-cols-[minmax(0,1fr)_32px] sm:grid-cols-[minmax(0,1fr)_96px_32px] md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_96px_32px] items-center gap-x-4';
</script>

<svelte:head>
	<title>{t('settings.pageTitle', { title: t('settings.superAdmin') })}</title>
</svelte:head>

{#snippet newOrg()}
	<Button variant="outline" size="sm" onclick={() => (creating = true)} icon="plus">
		{t('settings.newOrg')}
	</Button>
{/snippet}

<SettingsPage title={t('settings.superAdmin')} actions={newOrg}>
	<SettingsSection id="organizations" title={label('organizations')} count={data.orgs.length}>
		<section>
			<div class="border-t border-divider">
				<div
					class={[
						ORG_GRID,
						'hidden h-10 border-b border-divider text-small font-medium text-muted-foreground sm:grid'
					]}
				>
					<span>{t('common.name')}</span>
					<span class="text-right">{t('common.projects')}</span>
					<span class="text-right">{t('settings.members')}</span>
					<span>{t('common.created')}</span>
				</div>
				<ul>
					{#each data.orgs as org (org.name)}
						<li class={[ORG_GRID, 'min-h-12 border-b border-divider py-2']}>
							<a
								class="flex min-w-0 items-center gap-2.5 font-medium hover:text-link"
								href={entityHref(org.name)}
							>
								<OrgMark name={org.display_name} src={org.avatar_url} class="size-6 text-body" />
								<span class="truncate">{org.display_name}</span>
								{#if org.display_name !== org.name}
									<span class="truncate font-mono text-small font-normal text-muted-foreground">
										{org.name}
									</span>
								{/if}
							</a>
							<span class="hidden text-right tabular-nums sm:block">
								{org.project_count.toLocaleString('en-US')}
							</span>
							<!-- The count opens the org's members. -->
							<a
								class="hidden text-right tabular-nums hover:text-link hover:underline sm:block"
								href={orgHref(org.name, 'members')}
								aria-label={t('settings.membersOf', { n: org.member_count, org: org.display_name })}
							>
								{org.member_count.toLocaleString('en-US')}
							</a>
							<span
								class="hidden text-muted-foreground sm:block"
								{@attach hint(dateTime(org.created_at))}
							>
								{relativeTime(org.created_at, data.now)}
							</span>
						</li>
					{:else}
						<li class="border-b border-divider py-4 text-muted-foreground">
							{t('settings.noOrgsYet')}
						</li>
					{/each}
				</ul>
			</div>
		</section>
	</SettingsSection>
	<SettingsSection id="accounts" title={label('accounts')} count={data.users.length}>
		<section>
			<div
				class={[
					USER_GRID,
					'h-10 border-t border-b border-divider text-small font-medium text-muted-foreground'
				]}
			>
				<span>{t('common.name')}</span>
				<span class="hidden md:block">{t('common.organizations')}</span>
				<span class="hidden sm:block">{t('settings.joined')}</span>
				<span></span>
			</div>
			<ul>
				{#each data.users as user (user.id)}
					<li class={[USER_GRID, 'min-h-14 border-b border-divider py-2']}>
						<div class="flex min-w-0 items-center gap-3">
							<Avatar name={user.name} src={user.avatar_url} size="md" decorative />
							<div class="min-w-0 flex-1">
								<p class="flex items-center gap-2">
									<span class="truncate font-medium">{user.name}</span>
									{#if user.id === me}<span class="text-body text-muted-foreground"
											>{t('settings.you')}</span
										>{/if}
									{#if user.is_superadmin}
										<Chip label={t('settings.superAdmin')} />
									{/if}
								</p>
								<MetaRow class="mt-0.5">
									<MetaItem icon="mail">{user.email}</MetaItem>
									{#each ['google', 'github'] as const as provider (provider)}
										{#if user[provider]}<MetaItem icon="log-in"
												>{t('settings.providerSignIn', {
													provider: PROVIDER_NAMES[provider]
												})}</MetaItem
											>{/if}
									{/each}
								</MetaRow>
							</div>
						</div>
						<p
							class="hidden truncate text-body text-muted-foreground md:block"
							{@attach hint(
								user.orgs
									.map((o) => t('settings.orgWithRole', { org: o.name, admin: o.role === 'admin' }))
									.join(', ')
							)}
						>
							<!-- Spaced with margins: Svelte trims whitespace at the edges of tags. -->
							{#each user.orgs as org, i (org.name)}
								<span class={[i > 0 && 'ml-1']}
									><a class="hover:text-link" href={orgHref(org.name, 'members')}>{org.name}</a
									>{#if org.role === 'admin'}<span class="ml-1 text-faint"
											>{t('settings.adminOf')}</span
										>{/if}{#if i < user.orgs.length - 1},{/if}</span
								>
							{:else}
								<span class="text-faint">{t('settings.noOrgs')}</span>
							{/each}
						</p>
						<span
							class="hidden text-body text-muted-foreground sm:block"
							{@attach hint(t('settings.joinedAt', { when: dateTime(user.created_at) }))}
						>
							{relativeTime(user.created_at, data.now)}
						</span>
						<span class="flex justify-end">
							<UserMenu {user} self={user.id === me} />
						</span>
					</li>
				{/each}
			</ul>
		</section>
	</SettingsSection>
</SettingsPage>

<Dialog.Root
	bind:open={creating}
	onOpenChange={(o) => {
		if (o) return;
		creation.reset();
		displayName = '';
		orgId = '';
		importing = false;
	}}
>
	<Dialog.Content class="sm:max-w-md">
		<Dialog.Header>
			<Dialog.Title>{t('settings.newOrg')}</Dialog.Title>
		</Dialog.Header>
		<form method="POST" action="?/createOrg" class="grid gap-4" use:enhance={creation.enhance}>
			<OrgIdentityFields
				prefix="new-org"
				bind:displayName
				bind:id={orgId}
				invalid={!!creation.error}
			/>
			<WandbImportFields id="new-org-wandb" org={orgId.trim()} bind:on={importing} />
			<FormError error={creation.error} />
			<Dialog.Footer>
				<Dialog.Close>{t('common.cancel')}</Dialog.Close>
				<Button variant="primary" type="submit" pending={creation.pending}
					>{t('settings.createOrg')}</Button
				>
			</Dialog.Footer>
		</form>
	</Dialog.Content>
</Dialog.Root>
