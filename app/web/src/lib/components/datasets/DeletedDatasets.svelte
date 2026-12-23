<script lang="ts">
	import { Button, Icon, hint } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import MetaItem from '#lib/components/MetaItem.svelte';
	import MetaRow from '#lib/components/MetaRow.svelte';
	import { DialogSubject } from '#lib/data/dialog-subject.svelte.ts';
	import { TRASH_DAYS, daysLeft } from '#lib/datasets.ts';
	import type { TrashEntry } from '#lib/types.ts';
	import { bytes, dateTime } from '#lib/utils.ts';
	import PurgeDatasetDialog from './PurgeDatasetDialog.svelte';
	import RestoreDatasetDialog from './RestoreDatasetDialog.svelte';

	/** Admins only: datasets and folders deleted, waiting in the trash (D93, D132). */
	let { org, entries, now }: { org: string; entries: TrashEntry[]; now: number } = $props();

	const restoring = new DialogSubject<TrashEntry>();
	const purging = new DialogSubject<TrashEntry>();

	const left = (entry: TrashEntry) => {
		const days = daysLeft(entry.expires_at, now);
		return days ? t('datasets.daysLeft', { days }) : t('datasets.lastDay');
	};
</script>

<p class="mt-2 text-muted-foreground">
	{t('datasets.trashHint', { days: TRASH_DAYS })}
</p>

{#if entries.length}
	<table class="mt-4 w-full table-fixed border-collapse text-body">
		<thead>
			<tr class="h-10 border-b text-left text-small font-medium text-muted-foreground">
				<th class="px-2 font-medium">{t('common.name')}</th>
				<th class="hidden w-32 px-2 font-medium sm:table-cell">{t('common.project')}</th>
				<th class="w-44 px-2 sm:w-64"><span class="sr-only">{t('datasets.actions')}</span></th>
			</tr>
		</thead>
		<tbody>
			{#each entries as entry (entry.id)}
				<tr class="h-14 border-b border-divider">
					<td class="px-2 py-2">
						<div class="flex min-w-0 items-center gap-3">
							{#if entry.kind === 'folder'}
								<Icon
									name="folder"
									class="flex-none text-muted-foreground"
									aria-label={t('datasets.folder')}
								/>
							{:else}
								<Icon
									name="database"
									class="flex-none text-muted-foreground"
									aria-label={t('datasets.dataset')}
								/>
							{/if}
							<div class="min-w-0 flex-1">
								<p class="truncate font-mono text-body" {@attach hint(entry.path)}>
									{entry.path}{entry.kind === 'folder' ? '/' : ''}
								</p>
								<MetaRow class="mt-0.5 flex-nowrap">
									<MetaItem icon="hard-drive" title={t('common.size')}
										>{bytes(entry.bytes)}</MetaItem
									>
									<MetaItem icon="trash" title={t('datasets.deletedAt')}>
										{entry.deleted_by
											? t('datasets.deletedBy', {
													time: dateTime(entry.deleted_at),
													name: entry.deleted_by.name
												})
											: dateTime(entry.deleted_at)}
									</MetaItem>
								</MetaRow>
							</div>
						</div>
					</td>
					<td
						class="hidden truncate px-2 text-muted-foreground sm:table-cell"
						{@attach hint(entry.project ?? undefined)}
					>
						{entry.project ?? ''}
					</td>
					<td class="px-2">
						<div class="flex flex-wrap items-center justify-end gap-x-3 gap-y-1">
							{#if entry.moved_at === null}
								<span class="text-body text-muted-foreground">{t('datasets.beingMoved')}</span>
							{:else}
								<span class="text-body text-muted-foreground tabular-nums">{left(entry)}</span>
								<div class="flex gap-1">
									<Button variant="outline" size="sm" onclick={() => restoring.show(entry)}
										>{t('common.restore')}</Button
									>
									<Button
										variant="ghost"
										size="sm"
										class="text-muted-foreground hover:text-destructive"
										onclick={() => purging.show(entry)}
									>
										{t('datasets.purgeMore')}
									</Button>
								</div>
							{/if}
						</div>
					</td>
				</tr>
			{/each}
		</tbody>
	</table>
{:else}
	<p class="mt-4 text-body text-muted-foreground">{t('datasets.noneDeleted')}</p>
{/if}

<RestoreDatasetDialog bind:open={restoring.open} {org} entry={restoring.value} />
<PurgeDatasetDialog bind:open={purging.open} {org} entry={purging.value} />
