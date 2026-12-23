<script lang="ts">
	import { Button, hint } from '@cerulean-works/ui';
	import GitCommitVerticalIcon from '@lucide/svelte/icons/git-commit-vertical';
	import MetaItem from '#lib/components/MetaItem.svelte';
	import MetaRow from '#lib/components/MetaRow.svelte';
	import { DialogSubject } from '#lib/data/dialog-subject.svelte.ts';
	import { daysLeft } from '#lib/datasets.ts';
	import { t } from '#lib/i18n/index.ts';
	import { TRASH_DAYS } from '#lib/models.ts';
	import type { ModelTrashEntry } from '#lib/types.ts';
	import { bytes, dateTime } from '#lib/utils.ts';
	import PurgeModelDialog from './PurgeModelDialog.svelte';
	import RestoreModelDialog from './RestoreModelDialog.svelte';

	/** Admins only: models and versions deleted from the Models tab, waiting in the trash (D109). */
	let { org, entries, now }: { org: string; entries: ModelTrashEntry[]; now: number } = $props();

	const restoring = new DialogSubject<ModelTrashEntry>();
	const purging = new DialogSubject<ModelTrashEntry>();

	const left = (entry: ModelTrashEntry) => {
		const days = daysLeft(entry.expires_at, now);
		return days ? t('models.daysLeft', { n: days }) : t('models.lastDay');
	};
	const label = (entry: ModelTrashEntry) =>
		entry.kind === 'model' ? entry.model : `${entry.model}@${entry.number}`;
	const what = (entry: ModelTrashEntry) =>
		entry.kind === 'model'
			? t('models.modelWithVersions', { n: entry.versions })
			: t('common.version');
</script>

<p class="mt-2 text-muted-foreground">
	{t('models.trashIntro', { days: TRASH_DAYS })}
</p>

{#if entries.length}
	<table class="mt-4 w-full table-fixed border-collapse text-body">
		<thead>
			<tr class="h-10 border-b text-left text-small font-medium text-muted-foreground">
				<th class="px-2 font-medium">{t('common.name')}</th>
				<th class="hidden w-32 px-2 font-medium sm:table-cell">{t('common.project')}</th>
				<th class="w-44 px-2 sm:w-64"><span class="sr-only">{t('models.actions')}</span></th>
			</tr>
		</thead>
		<tbody>
			{#each entries as entry (`${entry.kind}:${entry.id}`)}
				<tr class="h-14 border-b border-divider">
					<td class="px-2 py-2">
						<p class="truncate font-mono text-body" {@attach hint(label(entry))}>
							{label(entry)}
						</p>
						<MetaRow class="mt-0.5 flex-nowrap gap-x-3">
							{#if entry.kind === 'model'}
								<MetaItem icon="box">{what(entry)}</MetaItem>
							{:else}
								<MetaItem>
									<!-- Not in the library's icon set. -->
									{#snippet lead()}<GitCommitVerticalIcon size={14} strokeWidth={1.75} />{/snippet}
									{what(entry)}
								</MetaItem>
							{/if}
							<MetaItem icon="hard-drive" title={t('common.size')}>{bytes(entry.bytes)}</MetaItem>
							<MetaItem icon="trash" title={t('models.deletedTime')}>
								{t('models.deletedAtBy', {
									when: dateTime(entry.deleted_at),
									who: entry.deleted_by?.name ?? null
								})}
							</MetaItem>
						</MetaRow>
					</td>
					<td
						class="hidden truncate px-2 text-muted-foreground sm:table-cell"
						{@attach hint(entry.project ?? undefined)}
					>
						{entry.project ?? ''}
					</td>
					<td class="px-2">
						<div class="flex flex-wrap items-center justify-end gap-x-3 gap-y-1">
							{#if !entry.moved}
								<span class="text-body text-muted-foreground">{t('models.stillMoving')}</span>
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
										{t('models.deleteForGoodMore')}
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
	<p class="mt-4 text-body text-muted-foreground">{t('models.trashEmpty')}</p>
{/if}

<RestoreModelDialog bind:open={restoring.open} {org} entry={restoring.value} />
<PurgeModelDialog bind:open={purging.open} {org} entry={purging.value} />
