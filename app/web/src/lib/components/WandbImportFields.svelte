<script lang="ts">
	import { Input, Label, Switch } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import Message from '#lib/components/Message.svelte';
	import { WANDB_FIELDS } from '#lib/wandb.ts';

	interface Props {
		/** The organization's name: the entity imported when none is entered. */
		org?: string;
		/** Whether to import; the fields are only sent while it's on. */
		on?: boolean;
		/** An entity and W&B server to start from, such as those an earlier import used. */
		entity?: string;
		url?: string;
		/** Prefixes the inputs' ids, for pages with more than one of these. */
		id?: string;
		/** Taller inputs, as on the setup page. */
		large?: boolean;
		/** Leaves out the switch: the form is always an import. */
		always?: boolean;
	}

	let {
		org = '',
		on = $bindable(false),
		entity = '',
		url = '',
		id = 'wandb',
		large = false,
		always = false
	}: Props = $props();

	const shown = $derived(always || on);
</script>

<div class={['grid gap-4', !always && 'rounded-lg border border-divider p-3.5']}>
	{#if !always}
		<div class="flex items-start justify-between gap-4">
			<div class="grid gap-1">
				<Label for="{id}-on">{t('imports.wandbRuns')}</Label>
				<p class="text-small leading-relaxed text-muted-foreground">
					{t('imports.wandbRunsHint')}
				</p>
			</div>
			<Switch id="{id}-on" bind:checked={on} class="mt-0.5" />
		</div>
	{/if}

	{#if shown}
		<input type="hidden" name={WANDB_FIELDS.on} value="on" />
		<div class="grid gap-2">
			<Label for="{id}-entity">{t('imports.wandbEntity')}</Label>
			<Input
				id="{id}-entity"
				name={WANDB_FIELDS.entity}
				value={entity}
				placeholder={org || t('datasets.example', { example: 'cerulean-ml' })}
				autocomplete="off"
				spellcheck="false"
				maxlength={128}
				class={[large && 'h-9']}
			/>
			<p class="text-small leading-relaxed text-muted-foreground">
				<Message text={t('imports.wandbEntityHint')}>
					{#snippet code(inner)}<code class="font-mono text-micro">{inner}</code>{/snippet}
				</Message>
				{#if org}{t('imports.wandbEntityBlank', { org })}{/if}
			</p>
		</div>
		<div class="grid gap-2">
			<Label for="{id}-key">{t('imports.wandbKey')}</Label>
			<Input
				id="{id}-key"
				name={WANDB_FIELDS.key}
				type="password"
				autocomplete="off"
				spellcheck="false"
				required
				class={[large && 'h-9']}
			/>
			<p class="text-small leading-relaxed text-muted-foreground">
				<Message text={t('imports.wandbKeyHint')}>
					{#snippet link(inner)}<a
							class="text-link hover:underline"
							href="https://wandb.ai/authorize"
							target="_blank"
							rel="noreferrer">{inner}</a
						>{/snippet}
				</Message>
			</p>
		</div>
		<div class="grid gap-2">
			<Label for="{id}-url"
				><Message text={t('imports.wandbServer')}
					>{#snippet note(inner)}<span class="font-normal text-faint">{inner}</span
						>{/snippet}</Message
				></Label
			>
			<Input
				id="{id}-url"
				name={WANDB_FIELDS.url}
				value={url}
				type="url"
				placeholder="https://api.wandb.ai"
				autocomplete="off"
				spellcheck="false"
				class={[large && 'h-9']}
			/>
			<p class="text-small leading-relaxed text-muted-foreground">
				{t('imports.wandbServerHint')}
			</p>
		</div>
	{/if}
</div>
