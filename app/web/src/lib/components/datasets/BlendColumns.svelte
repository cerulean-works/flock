<script lang="ts">
	import { Button, Input, Select, Switch, hint } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import {
		addedColumn,
		cellMark,
		columnProblems,
		parseValue,
		safeCast,
		sourceColumn,
		typeChoices
	} from '#lib/forks.ts';
	import type { BlendColumn, BlendPreview, ColumnFrom } from '#lib/types.ts';

	// The blend's column map (D175): a row per output column, a cell per source, each a menu of
	// that source's columns, Null, or a value.
	interface Props {
		columns: BlendColumn[];
		preview: BlendPreview | null;
		/** The sources' paths, in the dialog's order. */
		sources: string[];
		disabled?: boolean;
	}

	let { columns = $bindable(), preview, sources, disabled = false }: Props = $props();

	const schemaOf = (source: string) =>
		preview?.sources.find((s) => s.path === source)?.schema ?? [];
	const problems = $derived(preview?.problems ?? []);
	const names = $derived(new Set(columns.map((c) => c.name)));
	const MARKS = {
		renamed: t('datasets.markRenamed'),
		cast: t('datasets.markCast'),
		null: 'null',
		value: t('datasets.markValue')
	};

	/** One source shown at a time on small screens. */
	let shownSource = $state(0);

	function update(i: number, change: Partial<BlendColumn>) {
		columns = columns.map((c, j) => (j === i ? { ...c, ...change } : c));
	}

	function setFrom(i: number, source: string, from: ColumnFrom) {
		update(i, { from: { ...columns[i].from, [source]: from } });
	}

	function choose(i: number, source: string, choice: string) {
		const column = columns[i];
		if (choice === 'null') return setFrom(i, source, { null: true });
		if (choice === 'value') return setFrom(i, source, { value: '' });
		const name = choice.slice('col:'.length);
		const field = schemaOf(source).find((f) => f.name === name);
		setFrom(
			i,
			source,
			field && field.type !== column.type ? { column: name, cast: true } : { column: name }
		);
	}

	/** A type change keeps each column cell, marking casts again for the new type. */
	function retype(i: number, type: string) {
		const from: Record<string, ColumnFrom> = {};
		for (const [source, f] of Object.entries(columns[i].from)) {
			if ('column' in f) {
				const field = schemaOf(source).find((x) => x.name === f.column);
				from[source] =
					field && field.type !== type ? { column: f.column, cast: true } : { column: f.column };
			} else from[source] = f;
		}
		update(i, { type, from });
	}

	function move(i: number, by: -1 | 1) {
		const next = [...columns];
		[next[i], next[i + by]] = [next[i + by], next[i]];
		columns = next;
	}

	const choiceOf = (f: ColumnFrom | undefined) =>
		!f ? '' : 'null' in f ? 'null' : 'value' in f ? 'value' : `col:${f.column}`;

	function label(f: ColumnFrom | undefined): string {
		if (!f) return t('datasets.choose');
		if ('null' in f) return t('datasets.null');
		if ('value' in f) return t('datasets.value');
		return f.column;
	}

	const unused = $derived(
		sources.flatMap((s) => (preview?.unused[s] ?? []).map((c) => ({ source: s, ...c })))
	);
	const hasSource = $derived(
		columns.some((c) => sources.every((s) => c.from[s] && 'value' in c.from[s]))
	);
</script>

<div class="grid gap-3">
	{#if sources.length > 1}
		<div
			class="flex flex-wrap gap-1 sm:hidden"
			role="tablist"
			aria-label={t('datasets.sourceShown')}
		>
			{#each sources as s, k (s)}
				<Button
					size="sm"
					variant={k === shownSource ? 'secondary' : 'ghost'}
					role="tab"
					aria-selected={k === shownSource}
					onclick={() => (shownSource = k)}>{s}</Button
				>
			{/each}
		</div>
	{/if}
	<div class="overflow-x-auto">
		<table class="w-full border-collapse text-body">
			<thead>
				<tr class="border-b text-left text-small text-muted-foreground">
					<th class="min-w-56 px-2 py-2 font-medium">{t('datasets.columnInBlend')}</th>
					{#each sources as s, k (s)}
						<th
							class={[
								'min-w-44 px-2 py-2 font-medium',
								k !== shownSource && 'hidden sm:table-cell'
							]}
						>
							<span class="block truncate font-mono" {@attach hint(s)}>{s}</span>
						</th>
					{/each}
					<th class="w-24"><span class="sr-only">{t('datasets.orderAndRemove')}</span></th>
				</tr>
			</thead>
			<tbody>
				{#each columns as column, i (i)}
					{@const own = columnProblems(problems, column.name)}
					<tr class="border-b border-divider align-top">
						<td class="px-2 py-2">
							<div class="grid gap-1.5">
								<Input
									class="h-8 font-mono text-small"
									value={column.name}
									aria-label={t('datasets.nameOfColumn', { n: i + 1 })}
									{disabled}
									oninput={(e) => update(i, { name: e.currentTarget.value })}
								/>
								<div class="flex items-center gap-2">
									<Select.Root
										type="single"
										value={column.type}
										onValueChange={(v) => retype(i, v)}
										{disabled}
									>
										<Select.Trigger
											size="sm"
											class="h-7 min-w-0 flex-1 font-mono text-small"
											aria-label={t('datasets.typeOf', { column: column.name })}
										>
											<span class="truncate">{column.type}</span>
										</Select.Trigger>
										<Select.Content>
											{#each typeChoices(preview, column.type) as type (type)}
												<Select.Item value={type} label={type}
													><span class="font-mono text-small">{type}</span></Select.Item
												>
											{/each}
										</Select.Content>
									</Select.Root>
									<label class="flex items-center gap-1.5 text-small text-muted-foreground">
										<Switch
											checked={column.nullable}
											onCheckedChange={(on) => update(i, { nullable: on })}
											aria-label={t('datasets.canBeNull', { column: column.name })}
											{disabled}
										/>
										{t('datasets.nullable')}
									</label>
								</div>
								{#each own as p (p)}
									<p class="text-small text-destructive">
										{p.slice(column.name.length + 1).trim()}
									</p>
								{/each}
							</div>
						</td>
						{#each sources as s, k (s)}
							{@const from = column.from[s]}
							{@const mark = cellMark(column, s)}
							{@const bad = own.some((p) => p.includes(s))}
							<td class={['px-2 py-2', k !== shownSource && 'hidden sm:table-cell']}>
								<div class="grid gap-1.5">
									<Select.Root
										type="single"
										value={choiceOf(from)}
										onValueChange={(v) => choose(i, s, v)}
										{disabled}
									>
										<Select.Trigger
											size="sm"
											class={[
												'h-8 w-full font-mono text-small',
												bad && 'border-destructive text-destructive'
											]}
											aria-label={t('datasets.columnFrom', { column: column.name, source: s })}
										>
											<span class="truncate">{label(from)}</span>
										</Select.Trigger>
										<Select.Content>
											{#each [...schemaOf(s)].sort((a, b) => Number(b.type === column.type) - Number(a.type === column.type)) as f (f.name)}
												{@const ok = f.type === column.type || safeCast(f.type, column.type)}
												<Select.Item value="col:{f.name}" label={f.name} disabled={!ok}>
													<span class="font-mono text-small">{f.name}</span>
													<span class="ml-auto text-micro text-muted-foreground">
														{f.type === column.type
															? f.type
															: ok
																? `${f.type} → ${column.type}`
																: t('datasets.cannotBecome', { from: f.type, to: column.type })}
													</span>
												</Select.Item>
											{/each}
											<Select.Separator />
											<Select.Item value="null" label={t('datasets.null')}
												>{t('datasets.null')}</Select.Item
											>
											<Select.Item value="value" label={t('datasets.value')}
												>{t('datasets.valueMore')}</Select.Item
											>
										</Select.Content>
									</Select.Root>
									{#if from && 'value' in from}
										<Input
											class="h-7 font-mono text-small"
											value={String(from.value)}
											placeholder={t('datasets.valueEveryRow')}
											aria-label={t('datasets.valueOf', { column: column.name, source: s })}
											{disabled}
											oninput={(e) =>
												setFrom(i, s, { value: parseValue(e.currentTarget.value, column.type) })}
										/>
									{/if}
									{#if mark}
										<span
											class={[
												'w-fit rounded-sm px-1.5 text-micro',
												mark === 'cast'
													? 'bg-state-preempting/15 text-state-preempting'
													: 'bg-muted text-muted-foreground'
											]}>{MARKS[mark]}</span
										>
									{/if}
								</div>
							</td>
						{/each}
						<td class="px-1 py-2 text-right whitespace-nowrap">
							<Button
								variant="ghost"
								size="icon-sm"
								aria-label={t('datasets.moveUp', { name: column.name })}
								disabled={disabled || i === 0}
								onclick={() => move(i, -1)}
								icon="arrow-up"
							/>
							<Button
								variant="ghost"
								size="icon-sm"
								aria-label={t('datasets.moveDown', { name: column.name })}
								disabled={disabled || i === columns.length - 1}
								onclick={() => move(i, 1)}
								icon="arrow-down"
							/>
							<Button
								variant="ghost"
								size="icon-sm"
								aria-label={t('datasets.removeColumn', { name: column.name })}
								{disabled}
								onclick={() => (columns = columns.filter((_, j) => j !== i))}
								icon="trash"
							/>
						</td>
					</tr>
				{/each}
			</tbody>
		</table>
	</div>

	{#if !hasSource}
		<Button
			variant="outline"
			size="sm"
			class="w-fit"
			{disabled}
			onclick={() => (columns = [...columns, sourceColumn(sources, names)])}
			icon="plus"
		>
			{t('datasets.addSourceColumn')}
		</Button>
	{/if}

	{#if unused.length}
		<div>
			<h4 class="text-small font-medium text-muted-foreground">{t('datasets.notInBlend')}</h4>
			<ul class="mt-1 flex flex-wrap gap-1.5" aria-label={t('datasets.columnsNotInBlend')}>
				{#each unused as u (`${u.source}:${u.name}`)}
					<li>
						<Button
							variant="outline"
							size="sm"
							class="h-7 text-small"
							{disabled}
							{@attach hint(t('datasets.addColumnFrom', { column: u.name, source: u.source }))}
							onclick={() =>
								(columns = [...columns, addedColumn(u.name, u.type, u.source, sources, names)])}
							icon="plus"
						>
							<span class="font-mono">{u.name}</span>
							<span class="text-muted-foreground">{u.type} · {u.source}</span>
						</Button>
					</li>
				{/each}
			</ul>
		</div>
	{/if}
</div>
