<script lang="ts">
	import {
		AutoSave,
		Avatar,
		Button,
		Chip,
		CopyBlock,
		CopyButton,
		FormError,
		Icon,
		Input,
		Label,
		SavedTick,
		Select
	} from '@cerulean-works/ui';
	import { enhance } from '$app/forms';
	import AvatarField from '#lib/components/AvatarField.svelte';
	import BillingForm from '#lib/components/BillingForm.svelte';
	import BudgetWarnings from '#lib/components/BudgetWarnings.svelte';
	import DeleteOrgDialog from '#lib/components/DeleteOrgDialog.svelte';
	import FormRowMenu from '#lib/components/FormRowMenu.svelte';
	import DeletedProjectsSpend from '#lib/components/DeletedProjectsSpend.svelte';
	import MemberMenu from '#lib/components/MemberMenu.svelte';
	import Message from '#lib/components/Message.svelte';
	import MetaItem from '#lib/components/MetaItem.svelte';
	import MetaRow from '#lib/components/MetaRow.svelte';
	import OrgImport from '#lib/components/OrgImport.svelte';
	import S3Lifetimes from '#lib/components/S3Lifetimes.svelte';
	import SettingsPage from '#lib/components/SettingsPage.svelte';
	import SettingsSection from '#lib/components/SettingsSection.svelte';
	import DeletedDatasets from '#lib/components/datasets/DeletedDatasets.svelte';
	import AssistantSettings from '#lib/components/groups/AssistantSettings.svelte';
	import DeletedModels from '#lib/components/models/DeletedModels.svelte';
	import ModelRetention from '#lib/components/models/ModelRetention.svelte';
	import { Mutation } from '#lib/data/mutation.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import { SETTINGS_SUBHEADING } from '#lib/settings.ts';
	import type { Role } from '#lib/types.ts';
	import {
		dateTime,
		duration,
		formText,
		orgDisplayNameError,
		relativeTime,
		CREDITS
	} from '#lib/utils.ts';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const admin = $derived(data.org.role === 'admin');
	const ROLES: Record<Role, string> = { admin: t('settings.admin'), member: t('settings.member') };
	/** The sections this viewer sees, in the sidebar's order; the page shows those alone. */
	const has = (slug: string) => data.sections.some((s) => s.slug === slug);
	const label = (slug: string) => data.sections.find((s) => s.slug === slug)?.label ?? slug;

	// Invitations: the link is shown once, then the form is back for the next person.
	type Created = { url: string; email: string; role: Role; expires_at: number };
	let created = $state<Created | null>(null);
	let role = $state<Role>('member');
	const inviting = new Mutation<{ invite: Created }>({
		validate: (form) => (formText(form, 'email') ? null : t('settings.enterTheirEmail')),
		done: (data) => (created = data.invite)
	});
	const revoking = new Mutation({
		toastErrors: true,
		success: () => t('settings.inviteWithdrawn')
	});

	// Its display name is free to change; its ID (data.org.name) never does. It saves on Enter
	// or when the field is left (G4).
	const nameSave = new AutoSave();
	const naming = new Mutation({
		validate: (form) => orgDisplayNameError(formText(form, 'display_name')),
		done: nameSave.saved
	});
	let displayName = $derived(data.org.display_name);
	const renamed = $derived(displayName.trim() !== data.org.display_name);
	let nameForm = $state<HTMLFormElement>();
	let deleting = $state(false);
</script>

<svelte:head>
	<title>{t('common.settings')} · {data.org.display_name}</title>
</svelte:head>

<SettingsPage title={t('common.settings')} org>
	{#if has('general')}
		<SettingsSection id="general" title={label('general')}>
			<section>
				<div>
					<AvatarField kind="org" name={data.org.display_name} src={data.org.avatar_url} />
				</div>
				<form
					method="POST"
					action="?/displayName"
					class="mt-8 grid gap-2"
					bind:this={nameForm}
					use:enhance={(input) => (renamed ? naming.enhance(input) : input.cancel())}
				>
					<Label for="org-display-name">{t('settings.displayName')}</Label>
					<div class="relative">
						<Input
							id="org-display-name"
							name="display_name"
							bind:value={displayName}
							autocomplete="off"
							maxlength={128}
							class="pr-20"
							aria-invalid={!!naming.error}
							onblur={() => nameSave.save(nameForm, renamed)}
							onkeydown={(e) => {
								// Escape puts back what's saved, as Linear does; leaving then sends nothing.
								if (e.key === 'Escape') {
									displayName = data.org.display_name;
									e.currentTarget.blur();
								}
							}}
						/>
						<SavedTick saving={nameSave} pending={naming.pending} overlay />
					</div>
					<FormError error={naming.error} />
				</form>

				<div class="mt-8 grid gap-2">
					<Label for="org-id">{t('settings.id')}</Label>
					<!-- The copy button sits in the field's end, so the field keeps the column's width. -->
					<div class="relative">
						<Input id="org-id" value={data.org.name} readonly class="pr-10 font-mono text-body" />
						<CopyButton
							text={data.org.name}
							label={t('settings.copyId')}
							class="absolute top-1/2 right-1 -translate-y-1/2"
						/>
					</div>
					<p class="text-body text-muted-foreground">
						<Message text={t('settings.orgIdUse', { id: data.org.name })}>
							{#snippet code(inner)}<code class="font-mono text-small">{inner}</code>{/snippet}
						</Message>
					</p>
				</div>
			</section>
		</SettingsSection>
	{/if}
	{#if has('members')}
		<SettingsSection id="members" title={label('members')} count={data.members.length}>
			<section>
				<ul class="border-t border-divider">
					{#each data.members as member (member.id)}
						{@const self = member.id === data.me.id}
						<li class="flex min-h-14 items-center gap-3 border-b border-divider py-2">
							<Avatar name={member.name} src={member.avatar_url} size="md" decorative />
							<div class="min-w-0 flex-1">
								<p class="truncate font-medium">
									{member.name}{#if self}<span
											class="ml-2 text-body font-normal text-muted-foreground"
											>{t('settings.you')}</span
										>{/if}
								</p>
								<p class="truncate text-body text-muted-foreground">{member.email}</p>
							</div>
							<Chip label={ROLES[member.role]} />
							<span class="flex w-8 flex-none justify-end">
								<MemberMenu org={data.org.display_name} {member} {self} {admin} />
							</span>
						</li>
					{:else}
						<li class="border-b border-divider py-4 text-muted-foreground">
							{t('settings.noMembersYet')}
						</li>
					{/each}
				</ul>
			</section>

			{#if admin && data.invites}
				<section class="mt-12">
					<h3 class={SETTINGS_SUBHEADING}>{t('settings.invitePeople')}</h3>
					<p class="mt-2 text-muted-foreground">
						{t('settings.inviteNote')}
					</p>

					{#if created}
						<div class="mt-4 grid gap-3 rounded-lg border border-divider p-4">
							<p>
								<Message
									text={t('settings.inviteLinkFor', {
										email: created.email,
										admin: created.role === 'admin'
									})}
								>
									{#snippet email(inner)}<span class="font-medium">{inner}</span>{/snippet}
								</Message>
							</p>
							<CopyBlock text={created.url} />
							<p class="text-body text-muted-foreground">
								{t('settings.inviteShownOnce', { when: dateTime(created.expires_at) })}
							</p>
							<div>
								<Button variant="outline" onclick={() => (created = null)} icon="user-plus">
									{t('settings.inviteAnother')}
								</Button>
							</div>
						</div>
					{:else}
						<form
							method="POST"
							action="?/invite"
							class="mt-4 grid gap-2"
							use:enhance={inviting.enhance}
						>
							<div class="flex flex-wrap items-end gap-2">
								<div class="grid min-w-56 flex-1 gap-2">
									<Label for="invite-email">{t('settings.email')}</Label>
									<Input
										id="invite-email"
										name="email"
										type="email"
										placeholder={t('settings.example', { value: 'name@example.com' })}
										autocomplete="off"
										required
									/>
								</div>
								<div class="grid gap-2">
									<Label for="invite-role">{t('settings.role')}</Label>
									<input type="hidden" name="role" value={role} />
									<Select.Root type="single" bind:value={role}>
										<Select.Trigger id="invite-role" class="w-32">{ROLES[role]}</Select.Trigger>
										<Select.Content>
											<Select.Item value="member" label={ROLES.member}>{ROLES.member}</Select.Item>
											<Select.Item value="admin" label={ROLES.admin}>{ROLES.admin}</Select.Item>
										</Select.Content>
									</Select.Root>
								</div>
								<Button variant="primary" type="submit" pending={inviting.pending} icon="user-plus">
									{t('settings.createInvite')}
								</Button>
							</div>
							<FormError error={inviting.error} />
						</form>
					{/if}

					{#if data.invites.length}
						<h3 class="mt-8 text-body font-medium text-muted-foreground">
							{t('settings.pendingInvites')}
						</h3>
						<ul class="mt-2 border-t border-divider">
							{#each data.invites as invite (invite.id)}
								<!-- A member row's columns: the mark, who, the role, the row's action. -->
								<li class="group/row flex min-h-14 items-center gap-3 border-b border-divider py-2">
									<span
										class="grid size-7 flex-none place-items-center rounded-full border border-dashed border-border text-muted-foreground"
										aria-hidden="true"><Icon name="mail" size="sm" /></span
									>
									<div class="min-w-0 flex-1">
										<p class="truncate font-medium">{invite.email}</p>
										<MetaRow class="flex-nowrap">
											<MetaItem
												icon="rotate-ccw-clock"
												title={t('settings.invitedAt', { when: dateTime(invite.created_at) })}
											>
												{relativeTime(invite.created_at, data.now)}
											</MetaItem>
											<MetaItem
												icon="clock"
												title={t('settings.expiresAt', { when: dateTime(invite.expires_at) })}
											>
												{t('settings.timeLeft', { time: duration(invite.expires_at - data.now) })}
											</MetaItem>
										</MetaRow>
									</div>
									<Chip label={ROLES[invite.role]} />
									<span class="flex w-8 flex-none justify-end">
										<FormRowMenu
											name={t('settings.inviteFor', { email: invite.email })}
											action="?/revoke"
											fields={[['invite', invite.id]]}
											label={t('settings.withdrawInvite')}
											icon="x"
											submit={revoking.enhance}
										/>
									</span>
								</li>
							{/each}
						</ul>
					{/if}
				</section>
			{/if}
		</SettingsSection>
	{/if}
	{#if has('budget')}
		<SettingsSection id="budget" title={label('budget')}>
			<section>
				<BillingForm billing={data.billing} {admin} credits={data.credits} />
			</section>

			{#if admin && data.warnings && !data.credits}
				<section
					class="mt-12 scroll-mt-8"
					id="budget-warnings"
					aria-label={t('settings.budgetWarnings')}
				>
					<BudgetWarnings org={data.org.name} warnings={data.warnings} />
				</section>
			{/if}

			{#if admin && data.deletedProjects}
				<section class="mt-12 scroll-mt-8" id="deleted-projects">
					<h3 class={SETTINGS_SUBHEADING}>{t('settings.deletedSpend')}</h3>
					<DeletedProjectsSpend
						projects={data.deletedProjects}
						currency={data.credits ? CREDITS : data.billing.currency}
					/>
				</section>
			{/if}
		</SettingsSection>
	{/if}
	{#if has('storage')}
		<SettingsSection id="storage" title={label('storage')}>
			<section class="scroll-mt-8" id="s3-keys" aria-label={t('settings.s3Lifetimes')}>
				<S3Lifetimes org={data.org} />
			</section>
			<section class="mt-12 scroll-mt-8" id="model-retention">
				<h3 class={SETTINGS_SUBHEADING}>{t('settings.modelRetention')}</h3>
				<ModelRetention org={data.org} />
			</section>
		</SettingsSection>
	{/if}
	{#if has('assistant')}
		<SettingsSection id="assistant" title={label('assistant')}>
			<section>
				<AssistantSettings org={data.org} />
			</section>
		</SettingsSection>
	{/if}
	{#if has('deleted')}
		<SettingsSection id="deleted" title={label('deleted')}>
			{#if data.deletedDatasets}
				<section
					class="scroll-mt-8"
					id="deleted-datasets"
					aria-label={t('settings.deletedDatasets')}
				>
					<DeletedDatasets org={data.org.name} entries={data.deletedDatasets} now={data.now} />
				</section>
			{/if}
			{#if data.deletedModels}
				<section
					class={['scroll-mt-8', data.deletedDatasets && 'mt-12']}
					id="deleted-models"
					aria-label={t('settings.deletedModels')}
				>
					<DeletedModels org={data.org.name} entries={data.deletedModels} now={data.now} />
				</section>
			{/if}
		</SettingsSection>
	{/if}
	{#if has('import')}
		<SettingsSection id="import" title={label('import')}>
			<section>
				<OrgImport
					org={data.org.name}
					label={data.org.display_name}
					job={data.import}
					superadmin={data.me.is_superadmin}
					now={data.now}
				/>
			</section>
		</SettingsSection>
	{/if}
	{#if has('general')}
		<!-- Last on the page, under a rule: apart from everything done here every day. -->
		<section class="mt-16 border-t border-divider pt-8">
			<h3 class={SETTINGS_SUBHEADING}>{t('settings.deleteOrg')}</h3>
			<p class="mt-2 text-muted-foreground">
				{t('settings.deleteOrgNote')}
			</p>
			<div class="mt-4">
				<Button
					variant="outline"
					class="text-destructive hover:text-destructive"
					onclick={() => (deleting = true)}
					icon="trash"
				>
					{t('settings.deleteOrgMore')}
				</Button>
			</div>
		</section>
	{/if}
</SettingsPage>

{#if admin}<DeleteOrgDialog bind:open={deleting} org={data.org} />{/if}
