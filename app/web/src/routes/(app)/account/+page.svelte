<script lang="ts">
	import { Button, Chip, Segmented, hint, type SegmentedOption } from '@cerulean-works/ui';
	import { enhance } from '$app/forms';
	import FormRowMenu from '#lib/components/FormRowMenu.svelte';
	import KeysSection from '#lib/components/KeysSection.svelte';
	import Message from '#lib/components/Message.svelte';
	import ProfileSettings from '#lib/components/ProfileSettings.svelte';
	import LanguagePicker from '#lib/components/LanguagePicker.svelte';
	import SettingsPage from '#lib/components/SettingsPage.svelte';
	import SettingsSection from '#lib/components/SettingsSection.svelte';
	import { Mutation } from '#lib/data/mutation.svelte.ts';
	import { accountSections, settingsTarget } from '#lib/settings.ts';
	import type { Theme } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import { appearance } from '#lib/appearance.svelte.ts';
	import { dateTime, relativeTime } from '#lib/utils.ts';
	import { entityHref } from '#lib/workspace/url.ts';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const label = (slug: string) => accountSections().find((s) => s.slug === slug)?.label ?? slug;

	const revocation = new Mutation({
		success: () => t('settings.machineSignedOut'),
		toastErrors: true
	});
	const defaultOrg = new Mutation<{ org: string }>({
		success: ({ org }) => {
			const name = data.profile.orgs.find((o) => o.name === org)?.display_name ?? org;
			return t('settings.defaultOrgChanged', { org: name });
		},
		toastErrors: true
	});

	const appearances = [
		{ value: 'light', label: t('settings.light'), icon: 'sun' },
		{ value: 'dark', label: t('settings.dark'), icon: 'moon' },
		{ value: 'system', label: t('settings.system'), icon: 'monitor' }
	] as const satisfies SegmentedOption<Theme>[];

	let theme = $derived(data.theme);
</script>

<svelte:head>
	<title>{t('settings.pageTitle', { title: t('settings.account') })}</title>
</svelte:head>

<SettingsPage title={t('settings.account')} target={(hash) => settingsTarget(hash, 'account')}>
	<SettingsSection id="profile" title={label('profile')}>
		<ProfileSettings profile={data.profile} />
	</SettingsSection>
	<SettingsSection
		id="organizations"
		title={label('organizations')}
		count={data.profile.orgs.length}
	>
		<section>
			{#if data.profile.orgs.length}
				<ul class="border-t border-divider">
					{#each data.profile.orgs as org (org.name)}
						<li class="flex h-12 items-center gap-3 border-b border-divider">
							<a
								class="min-w-0 truncate font-medium hover:text-link"
								href={entityHref(org.name)}
								{@attach hint(org.name)}>{org.display_name}</a
							>
							<Chip label={org.role === 'admin' ? t('settings.admin') : t('settings.member')} />
							{#if org.name === data.profile.default_org}
								<span class="ml-auto text-small text-muted-foreground">
									<Message text={t('settings.defaultOrg')}>
										{#snippet code(inner)}<code class="font-mono">{inner}</code>{/snippet}
									</Message>
								</span>
							{:else}
								<form
									method="POST"
									action="?/defaultOrg"
									class="ml-auto"
									use:enhance={defaultOrg.enhance}
								>
									<input type="hidden" name="org" value={org.name} />
									<Button
										type="submit"
										variant="ghost"
										size="sm"
										class="text-muted-foreground"
										disabled={defaultOrg.pending}
										{@attach hint(t('settings.defaultOrgHint'))}
									>
										{t('settings.makeDefault')}
									</Button>
								</form>
							{/if}
						</li>
					{/each}
				</ul>
			{:else}
				<p class="text-muted-foreground">{t('settings.noneYet')}</p>
			{/if}
		</section>
	</SettingsSection>
	<SettingsSection id="keys" title={label('keys')}>
		<KeysSection
			keys={data.keys}
			s3={data.s3}
			defaultOrg={data.profile.default_org}
			now={data.now}
		/>
	</SettingsSection>
	<SettingsSection id="sign-ins" title={label('sign-ins')}>
		<section>
			<table class="w-full table-fixed border-collapse text-body">
				<thead>
					<tr class="h-9 border-b border-divider text-left text-small text-muted-foreground">
						<th class="pr-2 font-normal">{t('settings.machine')}</th>
						<th class="hidden w-40 px-2 font-normal sm:table-cell">{t('settings.signedInAt')}</th>
						<th class="w-32 px-2 font-normal">{t('settings.lastUsed')}</th>
						<th class="w-12"><span class="sr-only">{t('settings.revoke')}</span></th>
					</tr>
				</thead>
				<tbody>
					{#each data.cliSessions as session (session.id)}
						{@const name = session.name || t('settings.unnamedMachine')}
						<tr class="group/row h-11 border-b border-divider">
							<td class="truncate pr-2">{name}</td>
							<td class="hidden px-2 text-muted-foreground sm:table-cell">
								{dateTime(session.created_at)}
							</td>
							<td class="px-2 text-muted-foreground">
								{session.last_used_at === null
									? t('settings.notUsedYet')
									: relativeTime(session.last_used_at, data.now)}
							</td>
							<td class="text-right">
								<FormRowMenu
									name={t('settings.signInOf', { name })}
									action="?/revokeCli"
									fields={[['id', session.id]]}
									label={t('settings.signMachineOut')}
									icon="log-out"
									submit={revocation.enhance}
								/>
							</td>
						</tr>
					{:else}
						<tr class="h-11 border-b border-divider">
							<td colspan="4" class="pr-2 text-muted-foreground">
								<Message text={t('settings.noSignIns')}>
									{#snippet code(inner)}<code class="font-mono text-small">{inner}</code>{/snippet}
								</Message>
							</td>
						</tr>
					{/each}
				</tbody>
			</table>
		</section>
	</SettingsSection>
	<SettingsSection id="appearance" title={label('appearance')}>
		<section>
			<Segmented
				bind:value={theme}
				options={appearances}
				label={t('settings.appearance')}
				onchange={(to) => appearance.set(to)}
			/>
		</section>
	</SettingsSection>
	<SettingsSection id="language" title={label('language')}>
		<section><LanguagePicker /></section>
	</SettingsSection>
</SettingsPage>
