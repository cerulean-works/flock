<script lang="ts">
	import { Button, Checkbox, Icon, Popover, Swatch, toast } from '@cerulean-works/ui';
	import MenuSearch from '#lib/components/MenuSearch.svelte';
	import { invalidate } from '$app/navigation';
	import {
		GROUPS,
		GroupsError,
		groupsApi,
		groupsCall,
		newGroupHref,
		type Group
	} from '#lib/groups.ts';
	import { t } from '#lib/i18n/index.ts';

	/**
	 * **Add to group** for an ungrouped run (D220): every group, searchable, with checkboxes, and
	 * **New group with this run…**. Nothing is pre-checked or recommended. The run is added by
	 * hand, so it stays whatever the groups' filters say (D216).
	 */

	interface Props {
		entity: string;
		project: string;
		run: { id: string; name: string };
		groups: Group[];
	}

	let { entity, project, run, groups }: Props = $props();

	let open = $state(false);
	let query = $state('');
	let chosen = $state<number[]>([]);
	let pending = $state(false);

	const matches = $derived(
		query.trim()
			? groups.filter((g) => g.name.toLowerCase().includes(query.trim().toLowerCase()))
			: groups
	);

	function onOpenChange(o: boolean) {
		if (!o) return;
		query = '';
		chosen = [];
	}

	function toggle(id: number, on: boolean) {
		chosen = on ? [...chosen, id] : chosen.filter((c) => c !== id);
	}

	async function add() {
		pending = true;
		const names = groups.filter((g) => chosen.includes(g.id)).map((g) => g.name);
		const failed: string[] = [];
		await Promise.all(
			chosen.map((id) =>
				groupsCall(groupsApi(entity, project, String(id)), {
					method: 'PATCH',
					body: { add: [run.id] }
				}).catch((err: unknown) => {
					failed.push(err instanceof GroupsError ? err.message : t('common.somethingWrong'));
				})
			)
		);
		await invalidate(GROUPS);
		pending = false;
		if (failed.length) {
			toast.error(failed[0]);
			return;
		}
		open = false;
		toast.success(
			names.length === 1
				? t('groups.addedToGroup', { run: run.name, group: names[0] })
				: t('groups.addedToGroups', { run: run.name, n: names.length })
		);
	}
</script>

<Popover.Root bind:open {onOpenChange}>
	<Popover.Trigger size="xs" class="flex-none">
		{t('groups.addToGroup')}
		<Icon name="chevron-down" size="xs" class="text-muted-foreground" />
	</Popover.Trigger>
	<Popover.Content
		align="start"
		class="w-72 gap-1 p-1.5"
		aria-label={t('groups.addRunToGroups', { run: run.name })}
	>
		<div class="grid gap-0.5 px-2 pt-1.5 pb-1">
			<span class="truncate font-medium">{t('groups.addRunTo', { run: run.name })}</span>
			<span class="text-small text-muted-foreground">{t('groups.pickGroups')}</span>
		</div>
		{#if groups.length > 5}
			<MenuSearch
				class="-mx-1.5 border-t"
				placeholder={t('groups.searchGroups')}
				label={t('groups.searchGroupsLabel')}
				bind:value={query}
			/>
		{/if}
		<div class="grid max-h-64 gap-px overflow-y-auto">
			{#each matches as g (g.id)}
				{@const checked = chosen.includes(g.id)}
				<label
					class={[
						'flex h-8 cursor-pointer items-center gap-2.5 rounded-md px-2 hover:bg-muted',
						checked && 'bg-selection/40'
					]}
				>
					<Checkbox {checked} onCheckedChange={(on) => toggle(g.id, on)} />
					<Swatch color={g.color} class="flex-none" />
					<span class="min-w-0 flex-1 truncate">{g.name}</span>
					<span class="text-small text-muted-foreground tabular-nums">{g.run_count}</span>
				</label>
			{:else}
				<p class="px-2 py-1.5 text-small text-muted-foreground">
					{groups.length ? t('groups.noGroupsMatch') : t('groups.noGroupsYet')}
				</p>
			{/each}
		</div>
		<Button
			variant="ghost"
			icon="plus"
			class="justify-start gap-2.5 px-2 font-normal [&_svg]:text-muted-foreground"
			href={newGroupHref(entity, project, { runs: [run.id] })}
		>
			{t('groups.newGroupWithRun')}
		</Button>
		<div class="mt-0.5 flex items-center gap-2 border-t border-divider px-1 pt-2 pb-1">
			<span class="flex-1 text-small leading-snug text-muted-foreground">
				{t('groups.addedByHandStays')}
			</span>
			<Button variant="primary" size="sm" disabled={!chosen.length || pending} onclick={add}>
				{t('groups.addTo', { n: chosen.length })}
			</Button>
		</div>
	</Popover.Content>
</Popover.Root>
