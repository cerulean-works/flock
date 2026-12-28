<script lang="ts">
	import { Button, Icon, typeInto } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import { untrack } from 'svelte';
	import { runValues } from '#lib/data/run-values.svelte.ts';
	import { changeTags } from '#lib/workspace/run-edits.ts';
	import { getWorkspace } from '#lib/workspace/workspace.svelte.ts';

	// Runs' tags as Notion's multi-select: chips in a field, the project's tags under it, each
	// change saved at once. In a ⋯ menu's Tags submenu, or the selection's Tags panel.

	/** The runs, by id. */
	let { ids }: { ids: readonly string[] } = $props();

	const ws = getWorkspace();

	/** Each tag on the runs, and how many of them have it: read when it opens, then kept here. */
	let tags = $state<[string, number][]>([]);
	$effect.pre(() => {
		const rows = ws.rowsOf(ids);
		untrack(() => {
			const counts: Record<string, number> = {};
			for (const r of rows) {
				const list = ws.cell(r, 'tags');
				if (Array.isArray(list)) for (const t of list) counts[t] = (counts[t] ?? 0) + 1;
			}
			tags = Object.entries(counts).toSorted(([a], [b]) => a.localeCompare(b));
		});
	});

	let query = $state('');
	let field = $state<HTMLInputElement | null>(null);
	let active = $state(0);

	/** The project's tags, with how many runs have each. */
	const known = $derived(runValues(ws.meta.entity, ws.meta.project, ['tags'], ws.group).tags ?? []);
	const q = $derived(query.trim().toLowerCase());
	const everywhere = (t: string) => tags.some(([tag, n]) => tag === t && n === ids.length);
	const options = $derived.by(() => {
		const out = known
			.map((v) => ({ tag: String(v.value), runs: v.runs }))
			.filter((o) => !everywhere(o.tag) && (!q || o.tag.toLowerCase().includes(q)));
		const typed = query.trim();
		if (typed && !/[\s,]/.test(typed) && !known.some((v) => v.value === typed))
			out.push({ tag: typed, runs: -1 });
		return out;
	});

	const send = (change: { add?: string; remove?: string }) => changeTags(ids, change);

	function addTag(tag: string) {
		const has = tags.find(([t]) => t === tag);
		tags = has
			? tags.map(([t, n]) => [t, t === tag ? ids.length : n])
			: [...tags, [tag, ids.length]];
		query = '';
		active = 0;
		void send({ add: tag });
		field?.focus();
	}

	function removeTag(tag: string) {
		tags = tags.filter(([t]) => t !== tag);
		void send({ remove: tag });
		field?.focus();
	}

	function onkeydown(e: KeyboardEvent) {
		if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
			e.preventDefault();
			const n = options.length;
			if (n) active = (active + (e.key === 'ArrowDown' ? 1 : n - 1)) % n;
		} else if (e.key === 'Enter' || (e.key === ',' && query.trim())) {
			e.preventDefault();
			const pick = options[active] ?? (query.trim() ? { tag: query.trim() } : null);
			if (pick) addTag(pick.tag);
		} else if (
			tags.length &&
			// A fresh press only: Backspace held to clear the text stops there (Harry). ⌃X, the
			// palette's remove, does the same.
			((e.key === 'Backspace' && !e.repeat && !query) ||
				(e.ctrlKey && !e.metaKey && e.key.toLowerCase() === 'x'))
		) {
			e.preventDefault();
			removeTag(tags[tags.length - 1][0]);
		}
	}
</script>

<!-- Keys typed here stay here: a menu around it would take letters and arrows for its own. -->
<!-- svelte-ignore a11y_no_static_element_interactions -->
<div
	class="text-body"
	onkeydown={(e) => {
		if (e.key !== 'Escape' && e.key !== 'Tab') e.stopPropagation();
	}}
	{@attach () => void queueMicrotask(() => field?.focus())}
>
	<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
	<div
		class="flex min-h-10 flex-wrap items-center gap-1 border-b border-divider px-2 py-1.5"
		onclick={() => field?.focus()}
	>
		{#each tags as [tag, n] (tag)}
			{@const some = n < ids.length}
			<span
				class={[
					'inline-flex h-6 max-w-full items-center rounded-md bg-muted text-small',
					some && 'text-muted-foreground'
				]}
			>
				{#if some}
					<!-- On only some of the runs: a click puts it on all of them. -->
					<Button
						variant="ghost"
						class="h-6 min-w-0 rounded-r-none pr-1 pl-2 text-small font-normal text-inherit hover:bg-transparent hover:text-foreground"
						aria-label={t('runs.tagEveryRun', { tag })}
						onclick={() => addTag(tag)}
					>
						<span class="truncate"
							>{tag}
							<span class="tabular-nums">{t('runs.tagOnSome', { n, total: ids.length })}</span
							></span
						>
					</Button>
				{:else}
					<span class="truncate py-0.5 pr-1 pl-2">{tag}</span>
				{/if}
				<Button
					variant="quiet"
					size="icon-xs"
					icon="x"
					class="w-5 flex-none rounded-l-none rounded-r-md hover:bg-transparent"
					aria-label={t('runs.removeTag', { tag })}
					onclick={() => removeTag(tag)}
				/>
			</span>
		{/each}
		<input
			bind:this={field}
			bind:value={query}
			{@attach typeInto}
			class="h-6 min-w-16 flex-1 bg-transparent px-1 outline-none placeholder:text-faint"
			placeholder={tags.length ? '' : t('runs.addTagMore')}
			aria-label={t('runs.addTag')}
			role="combobox"
			aria-expanded="true"
			aria-controls="tag-options"
			autocomplete="off"
			spellcheck="false"
			oninput={() => (active = 0)}
			{onkeydown}
		/>
	</div>
	<ul
		id="tag-options"
		role="listbox"
		class="max-h-60 overflow-y-auto p-1"
		aria-label={t('common.tags')}
	>
		{#each options as o, i (o.tag)}
			<li role="option" aria-selected={i === active}>
				<Button
					variant="ghost"
					class={['w-full justify-start gap-2 px-2 font-normal', i === active && 'bg-muted']}
					onpointermove={() => (active = i)}
					onclick={() => addTag(o.tag)}
				>
					{#if o.runs < 0}
						<Icon name="plus" size="sm" class="flex-none text-muted-foreground" />
						<span class="min-w-0 flex-1 truncate">{t('runs.createTag', { tag: o.tag })}</span>
					{:else}
						<span class="min-w-0 flex-1 truncate">{o.tag}</span>
						<span class="text-small text-muted-foreground tabular-nums">{o.runs}</span>
					{/if}
				</Button>
			</li>
		{:else}
			<li class="px-2 py-2 text-small text-muted-foreground">
				{t(known.length ? 'runs.noOtherTags' : 'runs.typeTag')}
			</li>
		{/each}
	</ul>
</div>
