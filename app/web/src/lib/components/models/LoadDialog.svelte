<script lang="ts">
	import { CopyBlock, Dialog } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import type { Scope } from '#lib/scope.ts';
	import { loadSnippet, pullSnippet } from '#lib/models.ts';

	interface Props {
		open: boolean;
		scope: Scope;
		name: string;
		/** The version shown. */
		number: number;
	}

	let { open = $bindable(), scope, name, number }: Props = $props();

	// The primary version's ref has no number, so it follows the primary as it moves. A
	// project's model is named by its path and `project` (D162).
	const base = $derived(scope.project === null ? `${scope.org}/${name}` : name);
	const snippets = $derived([
		{ label: t('models.primaryVersion'), ref: base },
		{ label: t('models.versionNumber', { version: number }), ref: `${base}@${number}` }
	]);
</script>

<Dialog.Root bind:open>
	<Dialog.Content class="sm:max-w-3xl">
		<Dialog.Header>
			<Dialog.Title>{t('models.loadTitle', { version: number })}</Dialog.Title>
		</Dialog.Header>
		<div class="grid gap-4">
			{@render section(t('models.inPython'), loadSnippet)}
			{@render section(t('models.fromShell'), pullSnippet)}
		</div>
	</Dialog.Content>
</Dialog.Root>

{#snippet section(title: string, code: (ref: string, project: string | null) => string)}
	<section class="grid gap-2" aria-label={title}>
		<h3 class="text-body font-medium">{title}</h3>
		{#each snippets as s (s.label)}
			<div class="grid gap-1.5">
				<p class="text-small text-muted-foreground">{s.label}</p>
				<CopyBlock text={code(s.ref, scope.project)} />
			</div>
		{/each}
	</section>
{/snippet}
