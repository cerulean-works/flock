<script lang="ts">
	import { Tabs, hint } from '@cerulean-works/ui';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import FormRowMenu from '#lib/components/FormRowMenu.svelte';
	import Message from '#lib/components/Message.svelte';
	import MetaItem from '#lib/components/MetaItem.svelte';
	import MetaRow from '#lib/components/MetaRow.svelte';
	import { Mutation } from '#lib/data/mutation.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import { groupKeys } from '#lib/s3.ts';
	import type { KeysTab, S3Config, S3Key, WandbKey } from '#lib/types.ts';
	import { dateTime, duration, relativeTime } from '#lib/utils.ts';
	import { withParam } from '#lib/workspace/url.ts';
	import S3KeyCreator from './S3KeyCreator.svelte';
	import WandbKeyCreator from './WandbKeyCreator.svelte';

	interface Props {
		/** The user's wandb keys. */
		keys: WandbKey[];
		/** The user's S3 keys and the orgs they can be for. */
		s3: S3Config & {
			keys: S3Key[];
			orgs: { name: string; display_name: string; s3_key_max_ttl: number | null }[];
		};
		/** The org a new S3 key is for at first. */
		defaultOrg: string | null;
		/** Seconds since the epoch, for "used 3 days ago". */
		now: number;
	}

	let { keys, s3, defaultOrg, now }: Props = $props();

	const TABS: { value: KeysTab; label: string }[] = [
		{ value: 'wandb', label: 'wandb' },
		{ value: 's3', label: 'S3' }
	];
	// In the URL (`?keys=s3`), so a tab can be linked to; switching never re-runs the load.
	let tabOverride = $state<KeysTab | null>(null);
	const urlTab = $derived<KeysTab>(
		TABS.find((option) => option.value === page.url.searchParams.get('keys'))?.value ?? 'wandb'
	);
	const tab = $derived(tabOverride ?? urlTab);

	function setTab(to: KeysTab) {
		if (to === tab) return;
		tabOverride = to;
		void goto(withParam(page.url, 'keys', to === 'wandb' ? null : to), {
			replace: true,
			reset: false
		}).finally(() => (tabOverride = null));
	}

	const removal = new Mutation({ success: () => t('settings.wandbKeyDeleted'), toastErrors: true });
	const s3Revocation = new Mutation<{ revokedS3: number }>({
		success: ({ revokedS3 }) => t('settings.s3KeysRevoked', { n: revokedS3 }),
		toastErrors: true
	});
	const groups = $derived(groupKeys(s3.keys));
	const orgName = (name: string | null) =>
		s3.orgs.find((o) => o.name === name)?.display_name ?? name ?? t('settings.deletedOrg');
</script>

{#snippet revoke(ids: number[], name: string)}
	<FormRowMenu
		{name}
		action="?/deleteS3Keys"
		fields={ids.map((id) => ['id', id])}
		label={t('settings.revokeKeys', { n: ids.length })}
		submit={s3Revocation.enhance}
	/>
{/snippet}

{#snippet wandbKeys()}
	{#if keys.length}
		<ul class="mt-4 divide-y divide-divider border-t border-divider">
			{#each keys as key (key.id)}
				<li class="group/row flex h-12 items-center gap-4">
					<span class="min-w-0 flex-1 truncate font-medium">{key.name}</span>
					<span class="font-mono text-small text-muted-foreground">{key.prefix}…</span>
					<span class="w-24 text-muted-foreground" {@attach hint(dateTime(key.created_at))}>
						{relativeTime(key.created_at, now)}
					</span>
					<FormRowMenu
						name={t('settings.keyNamed', { name: key.name })}
						action="?/deleteKey"
						fields={[['id', key.id]]}
						label={t('settings.deleteKey')}
						submit={removal.enhance}
					/>
				</li>
			{/each}
		</ul>
	{/if}
	<div class="mt-4">
		<WandbKeyCreator named />
	</div>
{/snippet}

<section>
	<Tabs.Root value={tab} onValueChange={(v) => setTab(v as KeysTab)} class="mt-4 gap-4">
		<!-- Pulled back by the trigger's 2px, so "wandb" starts on the section's edge. -->
		<Tabs.List aria-label={t('settings.keys')} class="-ml-0.5">
			{#each TABS as option (option.value)}
				<Tabs.Trigger value={option.value}>{option.label}</Tabs.Trigger>
			{/each}
		</Tabs.List>
		<Tabs.Content value="wandb">
			{@render wandbKeys()}
		</Tabs.Content>
		<Tabs.Content value="s3">
			<p class="text-muted-foreground">
				<Message text={t('settings.persistentKeys')}>
					{#snippet code(inner)}<code class="font-mono text-small whitespace-nowrap">{inner}</code
						>{/snippet}
				</Message>
			</p>
			{#if s3.keys.length}
				<ul class="mt-4 border-t border-divider">
					{#each groups.longLived as key (key.id)}
						<li class="group/row flex min-h-12 items-center gap-4 border-b border-divider py-2">
							<div class="min-w-0 flex-1">
								<p class="truncate font-medium">{key.name}</p>
								<MetaRow class="mt-0.5">
									<MetaItem mono>{key.access_key_id}</MetaItem>
									<MetaItem icon="building">{orgName(key.org)}</MetaItem>
									{#if key.read_only}<MetaItem icon="lock">{t('settings.readOnly')}</MetaItem>{/if}
								</MetaRow>
							</div>
							<span class="hidden w-36 text-body text-muted-foreground sm:block">
								{key.expires_at === null
									? t('settings.neverExpires')
									: t('settings.timeLeft', { time: duration(key.expires_at - now) })}
								<br />
								{key.last_used_at === null
									? t('settings.notUsedYet')
									: t('settings.usedAt', { when: relativeTime(key.last_used_at, now) })}
							</span>
							{@render revoke([key.id], t('settings.s3KeyNamed', { name: key.name }))}
						</li>
					{/each}
					{#each groups.ephemeral as group (group.id)}
						{@const used = Math.max(...group.keys.map((k) => k.last_used_at ?? -Infinity))}
						<li class="group/row flex min-h-12 items-center gap-4 border-b border-divider py-2">
							<div class="min-w-0 flex-1">
								<p class="truncate">
									<Message
										text={t('settings.ephemeralKeys', {
											n: group.keys.length,
											source: group.source
										})}
									>
										{#snippet source(inner)}<span class="font-medium">{inner}</span>{/snippet}
									</Message>
								</p>
								<MetaRow class="mt-0.5">
									<MetaItem icon={group.kind === 'machine' ? 'terminal' : 'key-round'}>
										{group.kind === 'machine'
											? t('settings.issuedToMachine')
											: t('settings.issuedToKey')}
									</MetaItem>
									<MetaItem icon="building">
										{[...new Set(group.keys.map((k) => orgName(k.org)))].join(', ')}
									</MetaItem>
								</MetaRow>
							</div>
							<span class="hidden w-36 text-body text-muted-foreground sm:block">
								{Number.isFinite(used)
									? t('settings.usedAt', { when: relativeTime(used, now) })
									: t('settings.notUsedYet')}
							</span>
							{@render revoke(
								group.keys.map((k) => k.id),
								t('settings.ephemeralKeysNamed', { source: group.source })
							)}
						</li>
					{/each}
				</ul>
			{/if}
			<div class="mt-4">
				{#if s3.orgs.length}
					<S3KeyCreator orgs={s3.orgs} initialOrg={defaultOrg} />
				{:else}
					<p class="text-muted-foreground">{t('settings.joinForBuckets')}</p>
				{/if}
			</div>
		</Tabs.Content>
	</Tabs.Root>
</section>
