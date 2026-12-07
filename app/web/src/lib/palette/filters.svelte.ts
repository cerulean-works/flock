/**
 * Filter and Sort in the palette: the page's own filters and sort (the same state its headers
 * edit), as levels to tick values in, type a date or a number into, and pick a way to sort.
 * The page that owns the state registers them (`filterCommands`, `sortCommands`).
 */
import type { CommandItem, IconName, Keymap, Level, PaletteController } from '@cerulean-works/ui';
import { untrack } from 'svelte';
import { SvelteURLSearchParams } from 'svelte/reactivity';
import { goto } from '$app/navigation';
import { page } from '$app/state';
import type { FilterValue } from '#lib/components/ColumnFilter.svelte';
import { shortcut } from '#lib/keys/registry.ts';
import type { ColumnKind, SortOrder } from '#lib/types.ts';
import type { ColumnFilterProps } from '#lib/workspace/column-filter.ts';
import {
	chipSegments,
	dropChip,
	joinSegments,
	setColumnFilter,
	writeFilters,
	type RunFilter
} from '#lib/workspace/filters.ts';
import { naturalOrder, orderWords } from '#lib/workspace/natural-order.ts';
import { entityHref, workspaceHref } from '#lib/workspace/url.ts';
import { parseWhen } from '#lib/workspace/when.ts';
import { ORDER, pageRunViews } from './context.svelte.ts';

/** A column the palette can filter or sort by, named as the table names it. */
export interface PaletteColumn {
	key: string;
	label: string;
	kind?: ColumnKind;
}

/** The page's filters, as the palette edits them (the same state as the headers' funnels). */
export interface PaletteFilters {
	columns: () => PaletteColumn[];
	/** The column's filter now: read inside the palette, so it follows each change. */
	props: (key: string) => ColumnFilterProps;
	/** Any filter in use. */
	active: () => boolean;
	/** The filters in effect, and a way to set them all (the match switch). */
	applied: () => readonly RunFilter[];
	set: (filters: RunFilter[]) => void;
	/** A chip's words after its column's name: "is any of Failed, Crashed", "≥ 0.001". */
	describe: (chip: RunFilter) => string;
	clear: () => void;
	/** The and/or builder. */
	advanced: () => void;
}

/** The page's sort. */
export interface PaletteSort {
	columns: () => PaletteColumn[];
	current: () => { key: string; order: SortOrder; byDefault: boolean };
	set: (key: string, order: SortOrder) => void;
	reset: () => void;
}

// `bool` has no icon of its own in the library's set (Lucide's toggle-left): the fallback.
const KIND_ICONS: Partial<Record<string, IconName>> = {
	num: 'hash',
	duration: 'timer',
	time: 'calendar',
	user: 'user',
	state: 'circle-dot',
	str: 'type',
	json: 'braces'
};

/** "Failed, Crashed", "≥ 0.001", "contains adam": what a column filters to now. */
function summary(p: ColumnFilterProps): string | undefined {
	if (!p.active) return undefined;
	if (p.kind === 'range') {
		const parts = [];
		if (p.range?.min) parts.push(`${p.date ? 'from' : '≥'} ${p.range.min.replace('T', ' ')}`);
		if (p.range?.max) parts.push(`${p.date ? 'to' : '≤'} ${p.range.max.replace('T', ' ')}`);
		return parts.join(', ');
	}
	if (p.kind === 'text') return `contains ${p.text}`;
	const names = (p.selected ?? []).map((v) => p.values?.find((o) => o.value === v)?.label ?? v);
	return names.length > 2
		? `${names.slice(0, 2).join(', ')} +${names.length - 2}`
		: names.join(', ');
}

/** The column a chip filters. */
const chipKey = (f: RunFilter): string =>
	'filters' in f ? (f.filters[0] ? chipKey(f.filters[0]) : '') : f.key;

/** A checklist's ticks while it's open, ahead of the URL catching up. */
const ticks = $state<Record<string, string[]>>({});

/** Filter: the columns, the ones in use first, each opening its values or its input. */
export function filterLevel(f: PaletteFilters): Level {
	// Which columns lead is settled as it opens: one set while it's open stays where it was
	// (Harry: setting several, nothing should move).
	// eslint-disable-next-line svelte/prefer-svelte-reactivity -- frozen on purpose, never rendered
	const inUse = () => new Set(chipSegments(f.applied()).flat().map(chipKey));
	// Frozen while this list is in view; read again on coming back to it.
	let usedAtOpen = inUse();
	// The switch, once shown, stays while the list is open (a filter removed doesn't shift it).
	let matchAtOpen = usedAtOpen.size > 1;
	// Taken off with ⌃X: gone from In use at once, ahead of the URL catching up (Harry).
	let dropped = $state<string[]>([]);
	return {
		id: 'filter',
		label: 'Filter',
		refresh: () => {
			usedAtOpen = inUse();
			matchAtOpen = usedAtOpen.size > 1;
		},
		items: () => {
			// What's in use is read from the chips, which see filters joined with or too.
			const segments = chipSegments(f.applied())
				.map((x) => x.filter((c) => !dropped.includes(chipKey(c))))
				.filter((x) => x.length);
			const chips = segments.flat();
			// A filter set inside joins In use as it arrives; one removed here keeps its place.
			for (const x of chips) usedAtOpen.add(chipKey(x));
			const column = (c: PaletteColumn): CommandItem => {
				const k = chips.findIndex((x) => chipKey(x) === c.key);
				return {
					id: c.key,
					label: c.label,
					group: usedAtOpen.has(c.key) ? 'In use' : 'Filter by',
					keywords: [c.key],
					detail: k >= 0 ? f.describe(chips[k]) : undefined,
					icon: KIND_ICONS[c.kind ?? 'str'] ?? 'list-filter',
					level: () =>
						columnFilterLevel(f, c, () => (dropped = dropped.filter((x) => x !== c.key))),
					// ⌃X: this filter goes, the others stay as they're joined.
					remove:
						k >= 0
							? () => {
									delete ticks[c.key];
									usedAtOpen.delete(c.key);
									dropped = [...dropped, c.key];
									f.set(joinSegments(dropChip(segments, k)));
								}
							: undefined
				};
			};
			const out: CommandItem[] = [];
			// With two filters or more, one switch: all of them, or any (the chips' joiners).
			if (chips.length > 1 || matchAtOpen) {
				const mode =
					segments.length === 1 ? 'any' : segments.every((x) => x.length === 1) ? 'all' : 'mixed';
				out.push({
					id: 'match',
					label:
						mode === 'any'
							? 'Match any filter'
							: mode === 'all'
								? 'Match all filters'
								: 'Match some with or',
					group: 'Match',
					keywords: ['and', 'or', 'any', 'all', 'match'],
					detail: mode === 'all' ? 'and' : 'or',
					icon: 'arrow-left-right',
					stay: true,
					run: () => f.set(joinSegments(mode === 'all' ? [chips] : chips.map((x) => [x])))
				});
			}
			const columns = f.columns().map(column);
			out.push(...columns.filter((c) => c.group === 'In use'));
			out.push(...columns.filter((c) => c.group !== 'In use'));
			out.push({
				id: 'advanced',
				label: 'Advanced (and / or)…',
				group: 'More',
				keywords: ['group'],
				run: f.advanced,
				icon: 'braces'
			});
			if (f.active())
				out.push({
					id: 'clear',
					label: 'Clear all filters',
					group: 'More',
					keywords: ['reset'],
					run: f.clear,
					icon: 'x',
					stay: true
				});
			return out;
		}
	};
}

/** One column's filter: its values to tick, or a value to type. */
function columnFilterLevel(f: PaletteFilters, c: PaletteColumn, opened: () => void): Level {
	const props = () => f.props(c.key);
	const clear = () => {
		delete ticks[c.key];
		props().onclear();
	};
	// Clearing stays: the next value may follow (Harry).
	const clearRow = (p: ColumnFilterProps): CommandItem[] =>
		p.active
			? [
					{
						id: 'clear',
						label: `Clear ${c.label} filter`,
						group: ' ',
						run: clear,
						icon: 'x',
						stay: true
					}
				]
			: [];
	const level = {
		id: `filter:${c.key}`,
		label: c.label,
		// As it opens, not as it is read ahead: its ticks start from what the page holds.
		opened: () => {
			delete ticks[c.key];
			opened();
		}
	};
	const first = props();
	if (first.kind === 'values')
		return {
			...level,
			checklist: true,
			clear,
			items: () => {
				const p = props();
				const ticked = new Set(ticks[c.key] ?? p.selected);
				const values: FilterValue[] = [
					...(p.values ?? []),
					...[...ticked]
						.filter((v) => !p.values?.some((o) => o.value === v))
						.map((v) => ({ value: v, label: v }))
				];
				return [
					...values.map((v): CommandItem => ({
						id: v.value,
						label: v.label,
						group: c.label,
						keywords: [v.value],
						detail: v.count != null ? String(v.count) : undefined,
						checked: ticked.has(v.value),
						toggle: () => {
							// Ticks made here lead: two quick ones land before the URL has the first.
							const was = ticks[c.key] ?? props().selected ?? [];
							const next = was.includes(v.value)
								? was.filter((x) => x !== v.value)
								: [...was, v.value];
							ticks[c.key] = next;
							props().onselect?.(next);
						}
					})),
					...clearRow(p)
				];
			}
		};
	const range = first.kind === 'range';
	const date = !!first.date;
	return {
		...level,
		input: {
			ops: range ? (date ? ['from', 'to'] : ['≥', '≤']) : ['contains'],
			placeholder: date ? '7d, yesterday, 2026-11-20…' : range ? 'A number…' : 'Text…',
			apply: (text, op) => {
				const p = props();
				if (!range) return void p.ontext?.(text.trim());
				const value = date ? parseWhen(text) : text.trim();
				if (value == null) return false;
				p.onrange?.({ ...p.range, [op === 0 ? 'min' : 'max']: value });
			}
		},
		items: () => {
			const p = props();
			const now = summary(p);
			return now
				? [
						{ id: 'now', label: `${c.label} ${now}`, group: 'Now', icon: 'list-filter' },
						...clearRow(p)
					]
				: [];
		}
	};
}

/**
 * The page's filters in the palette: Filter… at its top, `F` straight into it, and the run
 * views (My runs, Failed runs) as filters on the runs in view, in place of the app's.
 */
export function filterCommands(
	palette: PaletteController,
	keymap: Keymap,
	f: PaletteFilters
): () => void {
	const stops = [
		palette.source({
			id: 'filter',
			order: ORDER.filter,
			items: () => [
				{
					id: 'filter',
					label: 'Filter…',
					group: 'This page',
					keywords: ['filter', 'where'],
					keys: keymap.lookup('filter'),
					icon: 'list-filter',
					level: () => filterLevel(f)
				}
			]
		}),
		palette.source({
			id: 'page-run-views',
			order: ORDER.runViews,
			items: () => runViews((mine, failed) => f.set(narrowed(f.applied(), mine, failed)))
		}),
		keymap.register({ shortcuts: [shortcut('filter', () => palette.show(filterLevel(f)))] })
	];
	// Untracked: the effect that calls this must not come to depend on the count it changes.
	untrack(() => pageRunViews.count++);
	return () => {
		stops.forEach((stop) => stop());
		untrack(() => pageRunViews.count--);
	};
}

/** The filters with a view's added (mine, failed), the others kept. */
function narrowed(filters: readonly RunFilter[], mine: boolean, failed: boolean): RunFilter[] {
	const me = page.data.shell?.me?.id as number | undefined;
	let out = [...filters];
	if (mine && me != null) out = setColumnFilter(out, 'owner', 'user', { values: [String(me)] });
	if (failed) out = setColumnFilter(out, 'state', 'state', { values: ['failed', 'crashed'] });
	return out;
}

/** The lists asked for most, as commands (H11): each a filter on the runs in view (Harry). */
function runViews(show: (mine: boolean, failed: boolean) => void): CommandItem[] {
	return [
		{
			id: 'mine',
			label: 'My runs',
			group: 'Views',
			keywords: ['mine', 'show'],
			run: () => show(true, false),
			icon: 'user'
		},
		{
			id: 'mine-failed',
			label: 'My failed runs',
			group: 'Views',
			keywords: ['mine', 'crashed', 'show'],
			run: () => show(true, true),
			icon: 'activity'
		},
		{
			id: 'failed',
			label: 'Failed runs',
			group: 'Views',
			keywords: ['crashed', 'show', 'errors'],
			run: () => show(false, true),
			icon: 'activity'
		}
	];
}

/**
 * The run views where no page offers its filters: on the org's runs, its own filters; elsewhere
 * the project's runs so filtered, else the org's.
 */
export function orgRunViews(org: string): CommandItem[] {
	return runViews((mine, failed) => {
		if (page.route?.id === '/(app)/[entity]' && page.params.entity === org) {
			// eslint-disable-next-line svelte/prefer-svelte-reactivity -- built to go to, never rendered
			const url = new URL(page.url.href);
			if (mine) url.searchParams.set('owner', 'me');
			if (failed) url.searchParams.set('state', 'failed');
			// eslint-disable-next-line svelte/no-navigation-without-resolve -- this page, other params
			return void goto(url, { replace: true, reset: false });
		}
		const project = page.params.project;
		if (project && (page.data.shell?.me || !mine)) {
			const filters = writeFilters(narrowed([], mine, failed)) ?? '';
			return void goto(workspaceHref(org, project, new SvelteURLSearchParams({ filters })));
		}
		const params = [mine && 'owner=me', failed && 'state=failed'].filter(Boolean).join('&');
		// eslint-disable-next-line svelte/no-navigation-without-resolve -- built with resolve()
		void goto(`${entityHref(org)}?${params}`);
	});
}

/** Sort: the columns shown, the one sorting first; Enter opens its two ways. */
export function sortLevel(s: PaletteSort): Level {
	const firstAtOpen = s.current().key;
	return {
		id: 'sort',
		label: 'Sort',
		items: () => {
			const now = s.current();
			const cols = s.columns();
			const column = (c: PaletteColumn): CommandItem => ({
				id: c.key,
				label: c.label,
				group: 'Sort by',
				keywords: [c.key],
				detail: c.key === now.key ? orderWords(c.kind)[now.order] : undefined,
				checked: c.key === now.key,
				level: () => sortColumnLevel(s, c)
			});
			const out = [
				...cols.filter((c) => c.key === firstAtOpen),
				...cols.filter((c) => c.key !== firstAtOpen)
			].map(column);
			if (!now.byDefault)
				out.push({
					id: 'reset',
					label: 'Reset sort',
					group: 'More',
					keywords: ['default'],
					run: s.reset,
					icon: 'x'
				});
			return out;
		}
	};
}

/** A column's two ways, the one it sorts by naturally first (a loss lowest, a score highest). */
function sortColumnLevel(s: PaletteSort, c: PaletteColumn): Level {
	const natural = naturalOrder(c.key, c.kind);
	const ways: SortOrder[] = natural === 'asc' ? ['asc', 'desc'] : ['desc', 'asc'];
	return {
		id: `sort:${c.key}`,
		label: c.label,
		items: () => {
			const now = s.current();
			const words = orderWords(c.kind);
			return ways.map((o) => ({
				id: o,
				label: words[o],
				group: c.label,
				keywords: [o === 'asc' ? 'ascending' : 'descending'],
				icon: o === 'asc' ? 'arrow-up' : 'arrow-down',
				detail: now.key === c.key && now.order === o ? 'Now' : undefined,
				run: () => s.set(c.key, o)
			}));
		}
	};
}

/** The page's sort in the palette: Sort… at its top, and `⇧ S` straight into it. */
export function sortCommands(
	palette: PaletteController,
	keymap: Keymap,
	s: PaletteSort
): () => void {
	const stops = [
		palette.source({
			id: 'sort',
			order: ORDER.sort,
			items: () => [
				{
					id: 'sort',
					label: 'Sort…',
					group: 'This page',
					keywords: ['sort', 'order'],
					keys: keymap.lookup('sort'),
					icon: 'arrow-up-down',
					level: () => sortLevel(s)
				}
			]
		}),
		keymap.register({ shortcuts: [shortcut('sort', () => palette.show(sortLevel(s)))] })
	];
	return () => stops.forEach((stop) => stop());
}
