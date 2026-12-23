<script lang="ts">
	import { Input, Label } from '@cerulean-works/ui';
	import { untrack } from 'svelte';
	import Message from '#lib/components/Message.svelte';
	import { t } from '#lib/i18n/index.ts';
	import { slugify } from '#lib/utils.ts';

	interface Props {
		/** The display name typed so far (the `display_name` field). */
		displayName?: string;
		/** The ID typed so far, or suggested from the display name (the `id` field). */
		id?: string;
		/** Prefixes the inputs' ids, for pages with more than one form. */
		prefix?: string;
		/** Taller inputs, as on the setup page. */
		large?: boolean;
		invalid?: boolean;
	}

	let {
		displayName = $bindable(''),
		id = $bindable(''),
		prefix = 'org',
		large = false,
		invalid = false
	}: Props = $props();

	// The ID follows the display name until it's typed in by hand (a refused form's kept ID
	// counts, unless it is the suggestion). Clearing it hands it back to the suggestion.
	let edited = $state(untrack(() => !!id && id !== slugify(displayName)));
</script>

<div class="grid gap-2">
	<Label for="{prefix}-display-name">{t('settings.displayName')}</Label>
	<Input
		id="{prefix}-display-name"
		name="display_name"
		autocomplete="organization"
		placeholder={t('settings.example', { value: 'Cerulean Research' })}
		value={displayName}
		oninput={(e) => {
			displayName = e.currentTarget.value;
			if (!edited) id = slugify(displayName);
		}}
		maxlength={128}
		class={[large && 'h-9']}
		aria-invalid={invalid}
		required
	/>
</div>
<div class="grid gap-2">
	<Label for="{prefix}-id">{t('settings.id')}</Label>
	<Input
		id="{prefix}-id"
		name="id"
		placeholder={t('settings.example', { value: 'cerulean-research' })}
		autocomplete="off"
		spellcheck="false"
		value={id}
		oninput={(e) => {
			id = e.currentTarget.value;
			edited = !!id;
		}}
		maxlength={128}
		class={['font-mono text-body', large && 'h-9']}
		aria-invalid={invalid}
		required
	/>
	<p class="text-small leading-relaxed text-muted-foreground">
		<Message text={t('settings.orgIdNote')}>
			{#snippet code(inner)}<code class="rounded-sm bg-muted px-1 py-px font-mono text-micro"
					>{inner}</code
				>{/snippet}
		</Message>
	</p>
</div>
