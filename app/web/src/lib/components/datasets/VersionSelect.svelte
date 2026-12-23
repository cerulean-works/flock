<script lang="ts">
	import { Button, Select } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import { untrack } from 'svelte';
	import { datasetCall, datasetsApi } from '#lib/datasets.ts';
	import type { Scope } from '#lib/scope.ts';
	import type { DatasetVersion, VersionsPage } from '#lib/types.ts';
	import Skeleton from '#lib/components/Skeleton.svelte';

	// A dataset's version, for a blend source or a fork: the latest (an empty value), or one of
	// its versions, each shown with its tags and rows. Another dataset goes back to the latest.

	interface Props {
		value: string;
		/** The scope of the dataset chosen. */
		scope: Scope;
		/** The dataset chosen; its versions are read when it changes. */
		path: string;
		disabled?: boolean;
		id?: string;
		'aria-label'?: string;
	}

	let {
		value = $bindable(''),
		scope,
		path,
		disabled = false,
		id,
		'aria-label': ariaLabel
	}: Props = $props();

	let versions = $state<DatasetVersion[] | null>(null);
	let latest = $state<number | null>(null);
	let cursor = $state<number | null>(null);
	let failed = $state<string | null>(null);
	/** The select's value for the latest; not a tag, since tags can't start with `:`. */
	const LATEST = ':latest';
	/** The dataset the value was chosen for; another one resets it. */
	let chosenFor = untrack(() => `${scope.project ?? ''}:${path}`);

	$effect(() => {
		const at = path;
		const chosen = `${scope.project ?? ''}:${at}`;
		if (chosen !== chosenFor) {
			chosenFor = chosen;
			value = '';
		}
		versions = null;
		failed = null;
		const controller = new AbortController();
		datasetCall<VersionsPage>(datasetsApi(scope, 'versions', { path: at }), {
			signal: controller.signal
		})
			.then((page) => {
				versions = page.versions;
				latest = page.latest;
				cursor = page.cursor;
			})
			.catch((e: Error) => {
				if (!controller.signal.aborted) failed = e.message;
			});
		return () => controller.abort();
	});

	async function older() {
		if (cursor === null) return;
		const page = await datasetCall<VersionsPage>(datasetsApi(scope, 'versions', { path, cursor }));
		versions = [...(versions ?? []), ...page.versions];
		cursor = page.cursor;
	}

	/** The chosen version, or the one a tag names, for the trigger. */
	const chosen = $derived(
		versions?.find((v) => String(v.version) === value || v.tags.includes(value)) ?? null
	);
	/** The version the trigger names: the chosen one, or the latest. */
	const shown = $derived(value ? chosen : (versions?.find((v) => v.version === latest) ?? null));
	const other = $derived(/^\d+$/.test(value) ? `v${value}` : value);
	const rowsOf = (v: DatasetVersion) => t('datasets.nRows', { n: v.rows });
	/** What follows the trigger's name: the version's number (for the latest), tags and rows. */
	const detail = $derived(
		[
			!value && latest !== null ? `v${latest}` : null,
			...(value ? (chosen?.tags ?? []) : []),
			shown ? rowsOf(shown) : null
		]
			.filter(Boolean)
			.join(' · ')
	);
</script>

<Select.Root
	type="single"
	bind:value={() => value || LATEST, (v) => (value = v === LATEST ? '' : v)}
	{disabled}
>
	<Select.Trigger {id} class="h-8 w-full min-w-0 font-normal" aria-label={ariaLabel}>
		<span class="flex min-w-0 gap-1.5 tabular-nums">
			<span class="shrink-0"
				>{value ? (chosen ? `v${chosen.version}` : other) : t('datasets.latest')}</span
			>
			{#if detail}<span class="truncate text-muted-foreground">· {detail}</span>{/if}
		</span>
	</Select.Trigger>
	<Select.Content class="max-h-80 min-w-72" align="end">
		<Select.Item value={LATEST} label={t('datasets.latest')}>
			<span class="flex-1">{t('datasets.latest')}</span>
			{#if latest !== null}<span class="text-muted-foreground tabular-nums">v{latest}</span>{/if}
		</Select.Item>
		<Select.Separator />
		{#if failed}
			<p class="px-2 py-1.5 text-small text-destructive">{failed}</p>
		{:else if versions === null}
			<Skeleton shape="lines" class="px-2" />
		{:else}
			{#each versions as v (v.version)}
				<Select.Item value={String(v.version)} label="v{v.version}">
					<span class="w-8 shrink-0 tabular-nums">v{v.version}</span>
					<span class="flex min-w-0 flex-1 flex-wrap gap-1">
						{#each v.tags as tag (tag)}
							<span class="rounded-sm bg-secondary px-1.5 text-micro text-secondary-foreground"
								>{tag}</span
							>
						{/each}
					</span>
					<span class="shrink-0 text-small text-muted-foreground tabular-nums">{rowsOf(v)}</span>
				</Select.Item>
			{/each}
			{#if cursor !== null}
				<Button
					variant="ghost"
					size="sm"
					class="w-full justify-start px-1.5 font-normal text-link"
					onclick={older}>{t('datasets.olderVersions')}</Button
				>
			{/if}
		{/if}
	</Select.Content>
</Select.Root>
