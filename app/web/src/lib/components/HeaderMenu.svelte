<script lang="ts">
	import { DropdownMenu, Icon, hint } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import MenuSearch from '#lib/components/MenuSearch.svelte';
	import { isInternalKey, metricLabel, type BestOrder } from '#lib/groups.ts';
	import type { SortOrder } from '#lib/types.ts';

	/**
	 * A column header's menu, beside its filter funnel: how to sort by the column, and, where
	 * runs are ranked (a group's page, Compare, the group editor), whether it's the column Best
	 * by reads and which way (D217). Its trigger is the sort's arrow: ↑ or ↓ while the column
	 * sorts the list, a faint ↕ on the header's hover otherwise (a chevron when it can't sort).
	 * The header must be a `group/h`.
	 */

	interface Props {
		/** The column's name, for the trigger's label. */
		label: string;
		sort?: {
			/** The way the column sorts the list, or null when another column does. */
			dir: SortOrder | null;
			onsort: (order: SortOrder) => void;
			/** Back to the list's own order; offered while the column sorts it. */
			onclear?: () => void;
		} | null;
		best?: {
			/** The column is the one Best by reads. */
			active: boolean;
			order: BestOrder | null;
			onbest: (order: BestOrder) => void;
			/** Other columns to rank by, in a submenu (a header that stands for the setting). */
			keys?: readonly string[];
			onpick?: (key: string) => void;
		} | null;
		disabled?: boolean;
	}

	let { label, sort = null, best = null, disabled = false }: Props = $props();

	const dir = $derived(sort?.dir ?? null);
	const what = $derived(t(sort ? 'lists.sort' : 'lists.options', { label }));

	let query = $state('');
	const others = $derived(
		(best?.keys ?? []).filter(
			(k) =>
				!isInternalKey(k) && (!query.trim() || k.toLowerCase().includes(query.trim().toLowerCase()))
		)
	);
	const SHOWN = 200;
	/** Radio groups take strings: nothing picked travels as the empty string. */
	const NONE = '';
</script>

<DropdownMenu.Root onOpenChange={() => (query = '')}>
	<!-- A press here is the menu's own, not one on the header (which drags or sorts). -->
	<DropdownMenu.Trigger
		{disabled}
		variant="ghost"
		size="icon-xs"
		icon={dir === 'asc'
			? 'arrow-up'
			: dir === 'desc'
				? 'arrow-down'
				: sort
					? 'arrow-up-down'
					: 'chevron-down'}
		class={[
			'h-5 overflow-hidden border-0 hover:text-foreground',
			// Room only while it's wanted: on the header's hover or focus, open, or sorting,
			// so a narrow column's name isn't cut for an icon nobody sees. Hidden, it also gives
			// back the header's 4px gap, so a right-aligned name ends on the column's edge.
			dir
				? 'w-5 text-foreground'
				: '-ml-1 w-0 text-faint opacity-0 group-focus-within/h:ml-0 group-focus-within/h:w-5 group-focus-within/h:opacity-100 group-hover/h:ml-0 group-hover/h:w-5 group-hover/h:opacity-100 focus-visible:ml-0 focus-visible:w-5 focus-visible:opacity-100 data-[state=open]:ml-0 data-[state=open]:w-5 data-[state=open]:opacity-100 pointer-coarse:ml-0 pointer-coarse:w-5 pointer-coarse:opacity-100'
		]}
		aria-label={dir
			? t(dir === 'asc' ? 'lists.sortedAscending' : 'lists.sortedDescending', { label })
			: what}
		{@attach hint(what)}
		onpointerdown={(e: PointerEvent) => e.stopPropagation()}
	/>
	<DropdownMenu.Content align="end" class="w-52 text-body font-normal text-foreground">
		{#if sort}
			<DropdownMenu.RadioGroup
				value={dir ?? NONE}
				onValueChange={(v: string) => v && sort.onsort(v as SortOrder)}
			>
				<DropdownMenu.RadioItem value="asc" closeOnSelect>
					<Icon
						name="arrow-up"
						size="sm"
						class="mr-1.5 inline align-[-2px] text-muted-foreground"
					/>
					{t('lists.sortAscending')}
				</DropdownMenu.RadioItem>
				<DropdownMenu.RadioItem value="desc" closeOnSelect>
					<Icon
						name="arrow-down"
						size="sm"
						class="mr-1.5 inline align-[-2px] text-muted-foreground"
					/>
					{t('lists.sortDescending')}
				</DropdownMenu.RadioItem>
			</DropdownMenu.RadioGroup>
			{#if dir && sort.onclear}
				<DropdownMenu.Item onSelect={sort.onclear} inset>{t('lists.clearSort')}</DropdownMenu.Item>
			{/if}
		{/if}
		{#if best}
			{#if sort}<DropdownMenu.Separator />{/if}
			<DropdownMenu.RadioGroup
				value={best.active ? (best.order ?? NONE) : NONE}
				onValueChange={(v: string) => v && best.onbest(v as BestOrder)}
			>
				<DropdownMenu.RadioItem value="asc" closeOnSelect
					>{t('lists.bestLowest')}</DropdownMenu.RadioItem
				>
				<DropdownMenu.RadioItem value="desc" closeOnSelect
					>{t('lists.bestHighest')}</DropdownMenu.RadioItem
				>
			</DropdownMenu.RadioGroup>
			{#if best.keys && best.onpick}
				{@const onpick = best.onpick}
				<DropdownMenu.Separator />
				<DropdownMenu.Sub>
					<DropdownMenu.SubTrigger>{t('lists.rankByAnother')}</DropdownMenu.SubTrigger>
					<DropdownMenu.SubContent class="w-64 p-0">
						<!-- Typing here filters the columns; keys go to the field, not the menu's typeahead. -->
						<MenuSearch
							placeholder={t('lists.searchColumnsMore')}
							label={t('lists.searchSummaryColumns')}
							bind:value={query}
							menu
						/>
						<div class="max-h-64 overflow-y-auto p-1">
							{#each others.slice(0, SHOWN) as k (k)}
								<DropdownMenu.Item onSelect={() => onpick(k)}>{metricLabel(k)}</DropdownMenu.Item>
							{:else}
								<p class="px-2 py-1.5 text-small text-muted-foreground">{t('lists.noColumns')}</p>
							{/each}
						</div>
					</DropdownMenu.SubContent>
				</DropdownMenu.Sub>
			{/if}
		{/if}
	</DropdownMenu.Content>
</DropdownMenu.Root>
