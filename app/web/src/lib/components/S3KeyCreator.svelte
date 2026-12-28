<script lang="ts">
	import { Button, Input, Label, Select, hint } from '@cerulean-works/ui';
	import Message from '#lib/components/Message.svelte';
	import { Mutation } from '#lib/data/mutation.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import { expiryChoices } from '#lib/s3.ts';
	import type { S3KeyCreated } from '#lib/types.ts';
	import { dateTime, formText } from '#lib/utils.ts';
	import AnchoredForm from './AnchoredForm.svelte';
	import SecretField from './SecretField.svelte';

	interface Props {
		/** The orgs a key can be for, with their maximum key lifetime (null: none). */
		orgs: { name: string; display_name: string; s3_key_max_ttl: number | null }[];
		/** The org picked at first: the user's default. */
		initialOrg: string | null;
	}

	let { orgs, initialOrg }: Props = $props();

	let org = $derived(initialOrg ?? orgs[0]?.name ?? '');
	const max = $derived(orgs.find((o) => o.name === org)?.s3_key_max_ttl ?? null);
	const choices = $derived(expiryChoices(max));
	// Seconds as text, or "never": the longest the org allows, up to 30 days.
	let ttl = $state(String(30 * 86_400));
	const chosen = $derived(choices.find((c) => String(c.seconds ?? 'never') === ttl));
	$effect(() => {
		// A choice the newly picked org doesn't allow falls back to its longest one that fits.
		if (!chosen || chosen.disabled) {
			const fallback = choices.filter((c) => !c.disabled).at(-1);
			ttl = String(fallback?.seconds ?? 'never');
		}
	});

	// Shown once: Flock stores no secret.
	let created = $state<S3KeyCreated | null>(null);
	const mutation = new Mutation<{ s3Key: S3KeyCreated }>({
		validate: (form) => (formText(form, 'name') ? null : t('s3.nameKey')),
		success: ({ s3Key }) => t('s3.keyCreated', { name: s3Key.name }),
		done: (data) => {
			created = data.s3Key;
			open = false;
		}
	});
	let open = $state(false);
	// Read and write unless the key is made read only.
	let permissions = $state<'write' | 'read'>('write');
	const PERMISSIONS = { write: t('s3.readWrite'), read: t('s3.readOnly') } as const;

	const orgLabel = (name: string) => orgs.find((o) => o.name === name)?.display_name ?? name;
</script>

{#if created}
	<div class="grid gap-3 rounded-lg border border-divider p-4">
		<p>
			<Message
				text={t('s3.keyCreatedBody', {
					name: created.name,
					org: orgLabel(created.org ?? ''),
					readOnly: created.read_only,
					expires: created.expires_at === null ? null : dateTime(created.expires_at)
				})}
			>
				{#snippet name(inner)}<span class="font-medium">{inner}</span>{/snippet}
			</Message>
		</p>
		<SecretField label={t('s3.accessKeyId')} value={created.access_key_id} copy />
		<SecretField label={t('s3.secretAccessKey')} value={created.secret_access_key} copy />
		<SecretField label={t('storage.endpoint')} value={created.endpoint} />
		<p class="text-body text-muted-foreground">{t('s3.copySecret')}</p>
		<div>
			<Button variant="outline" onclick={() => (created = null)} icon="key-round">
				{t('s3.createAnother')}
			</Button>
		</div>
	</div>
{:else}
	<!-- In a small form opened from the button, as a wandb key is (Harry): the same fields. -->
	<AnchoredForm
		bind:open
		title={t('s3.newKey')}
		submit={t('s3.createKey')}
		action="/account?/createS3Key"
		enhance={mutation.enhance}
		pending={mutation.pending}
		error={mutation.error}
		disabled={!org}
		align="start"
		wide
		onclosed={() => mutation.reset()}
	>
		{#snippet trigger(props)}
			<Button {...props} variant="outline" icon="key-round">{t('s3.createS3Key')}</Button>
		{/snippet}
		<div class="grid grid-cols-[auto_minmax(0,1fr)] items-center gap-x-3 gap-y-2 text-body">
			<Label for="s3-key-name" class="text-body font-normal text-muted-foreground"
				>{t('common.name')}</Label
			>
			<Input
				id="s3-key-name"
				name="name"
				class="h-8"
				placeholder={t('s3.keyExample')}
				autocomplete="off"
				maxlength={128}
			/>
			<Label for="s3-key-org" class="text-body font-normal text-muted-foreground">
				{t('common.organization')}
			</Label>
			<div>
				<input type="hidden" name="org" value={org} />
				<Select.Root type="single" bind:value={org}>
					<Select.Trigger id="s3-key-org" class="w-full">{orgLabel(org)}</Select.Trigger>
					<Select.Content>
						{#each orgs as option (option.name)}
							<Select.Item value={option.name} label={option.display_name}>
								{option.display_name}
							</Select.Item>
						{/each}
					</Select.Content>
				</Select.Root>
			</div>
			<Label for="s3-key-expiry" class="text-body font-normal text-muted-foreground">
				{t('s3.expiresAfter')}
			</Label>
			<div>
				<input type="hidden" name="ttl" value={ttl} />
				<Select.Root type="single" bind:value={ttl}>
					<Select.Trigger id="s3-key-expiry" class="w-full"
						>{chosen?.label ?? t('s3.choose')}</Select.Trigger
					>
					<Select.Content>
						{#each choices as choice (choice.label)}
							<Select.Item
								value={String(choice.seconds ?? 'never')}
								label={choice.label}
								disabled={choice.disabled !== null}
								{@attach hint(choice.disabled)}
							>
								{choice.label}
							</Select.Item>
						{/each}
					</Select.Content>
				</Select.Root>
			</div>
			<Label for="s3-key-permissions" class="text-body font-normal text-muted-foreground">
				{t('s3.permissions')}
			</Label>
			<div>
				{#if permissions === 'read'}<input type="hidden" name="read_only" value="on" />{/if}
				<Select.Root type="single" bind:value={permissions}>
					<Select.Trigger id="s3-key-permissions" class="w-full"
						>{PERMISSIONS[permissions]}</Select.Trigger
					>
					<Select.Content>
						{#each Object.entries(PERMISSIONS) as [value, label] (value)}
							<Select.Item {value} {label}>{label}</Select.Item>
						{/each}
					</Select.Content>
				</Select.Root>
			</div>
		</div>
	</AnchoredForm>
{/if}
