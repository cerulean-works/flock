<script lang="ts">
	import { Button, Icon, Picker } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import { scopeLabel } from '#lib/scope.ts';

	/** Where a move goes (D166): "Workspace", the org's own, or one of its projects. */
	interface Props {
		/** The project chosen; null for global. */
		value: string | null;
		/** The org's projects. */
		projects: readonly string[];
		id?: string;
		disabled?: boolean;
	}

	let { value = $bindable(), projects, id, disabled = false }: Props = $props();

	/** The workspace's row: the picker's values are strings, and no project has this name. */
	const WORKSPACE = '\0';

	// The workspace, then the projects. The scope shown is always offered, even if the list
	// doesn't have it.
	const items = $derived(
		[null, ...(value !== null && !projects.includes(value) ? [value] : []), ...projects].map(
			(scope) => ({
				value: scope ?? WORKSPACE,
				label: scopeLabel(scope),
				keywords: scope === null ? ['workspace'] : undefined
			})
		)
	);
</script>

<Picker
	bind:value={() => value ?? WORKSPACE, (next) => (value = next === WORKSPACE ? null : next)}
	{items}
	label={t('shell.searchProjects')}
	placeholder={t('shell.searchProjectsMore')}
	empty={t('shell.noProjectsMatch')}
	class="w-80"
>
	{#snippet trigger({ props })}
		<Button {...props} {id} {disabled} class="w-full justify-between font-normal">
			<span class="min-w-0 flex-1 truncate text-left">{scopeLabel(value)}</span>
			<Icon name="chevron-down" size="sm" class="text-muted-foreground" />
		</Button>
	{/snippet}
</Picker>
