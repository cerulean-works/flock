<script lang="ts">
	import { DropdownMenu, Icon, hint } from '@cerulean-works/ui';
	import MenuSearch from '#lib/components/MenuSearch.svelte';
	import { bestLabel, bestWords, isInternalKey, metricLabel, type BestOrder } from '#lib/groups.ts';
	import { t } from '#lib/i18n/index.ts';

	/** **Best by**: a summary column and lowest or highest (D217), shown as a trophy and the column. */

	interface Props {
		key: string | null;
		order: BestOrder | null;
		/** The `summary.*` columns to pick from. */
		keys: readonly string[];
		onchange: (key: string, order: BestOrder) => void;
		disabled?: boolean;
		/** Hover text, e.g. that the setting is the project's. */
		title?: string;
		/** Without an outline, among a page header's quieter controls. */
		quiet?: boolean;
		/** Which edge of the button the menu lines up with. */
		align?: 'start' | 'end';
		/** Its words while nothing is picked. */
		placeholder?: string;
	}

	let {
		key,
		order,
		keys,
		onchange,
		disabled = false,
		title,
		quiet = false,
		align = 'start',
		placeholder
	}: Props = $props();

	let query = $state('');
	// Columns Flock keeps for itself (`_runtime`, `_step`, …) aren't metrics to rank by.
	const metrics = $derived(keys.filter((k) => !isInternalKey(k)));
	const matches = $derived(
		query.trim()
			? metrics.filter((k) => k.toLowerCase().includes(query.trim().toLowerCase()))
			: metrics
	);
	const SHOWN = 200;
</script>

<DropdownMenu.Root onOpenChange={() => (query = '')}>
	<DropdownMenu.Trigger
		{disabled}
		variant={quiet ? 'quiet' : 'outline'}
		size={quiet ? 'bar' : 'md'}
		icon="trophy"
		class={['gap-1.5 font-normal', !quiet && 'pr-2 text-muted-foreground']}
		{@attach hint(t('groups.bestByHint', { best: bestWords(key, order), source: title }))}
	>
		<span class="sr-only">{t('groups.bestBy')}</span>
		<span class="max-w-48 truncate font-medium text-foreground"
			>{key ? bestLabel(key, order) : (placeholder ?? bestLabel(key, order))}</span
		>
		<Icon name="chevron-down" size="sm" class="text-muted-foreground" />
	</DropdownMenu.Trigger>
	<DropdownMenu.Content {align} class="w-64">
		<DropdownMenu.Group>
			<DropdownMenu.GroupHeading>{t('groups.bestIsThe')}</DropdownMenu.GroupHeading>
			<DropdownMenu.RadioGroup
				value={order ?? ''}
				onValueChange={(v: string) => key && onchange(key, v as BestOrder)}
			>
				<DropdownMenu.RadioItem value="asc" disabled={!key}
					>{t('groups.lowest')}</DropdownMenu.RadioItem
				>
				<DropdownMenu.RadioItem value="desc" disabled={!key}
					>{t('groups.highest')}</DropdownMenu.RadioItem
				>
			</DropdownMenu.RadioGroup>
		</DropdownMenu.Group>
		<DropdownMenu.Separator />
		<DropdownMenu.Group>
			<DropdownMenu.GroupHeading>{t('groups.summaryColumn')}</DropdownMenu.GroupHeading>
			<!-- Typing here filters the columns; keys go to the input, not the menu's typeahead. -->
			<MenuSearch
				class="-mx-1 mb-1 border-t"
				placeholder={t('groups.searchColumns')}
				label={t('groups.searchColumnsLabel')}
				bind:value={query}
				onkeydown={(e) => {
					if (e.key !== 'Escape' && e.key !== 'Tab') e.stopPropagation();
				}}
			/>
			<div class="max-h-64 overflow-y-auto">
				<DropdownMenu.RadioGroup
					value={key ?? ''}
					onValueChange={(v: string) => onchange(v, order ?? 'asc')}
				>
					{#each matches.slice(0, SHOWN) as k (k)}
						<DropdownMenu.RadioItem value={k} class="font-mono text-small" closeOnSelect>
							{metricLabel(k)}
						</DropdownMenu.RadioItem>
					{:else}
						<p class="px-1.5 py-1 text-small text-muted-foreground">{t('groups.noColumnsMatch')}</p>
					{/each}
				</DropdownMenu.RadioGroup>
			</div>
		</DropdownMenu.Group>
	</DropdownMenu.Content>
</DropdownMenu.Root>
