<script lang="ts">
	import { Button, hint, toast } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import type { HFImportList } from '#lib/hf.svelte.ts';
	import type { Scope } from '#lib/scope.ts';
	import type { HFImport } from '#lib/types.ts';
	import HFDatasetDialog from './HFDatasetDialog.svelte';
	import HFModelDialog from './HFModelDialog.svelte';

	// "Import from HF" on the Datasets and Models tabs (D124), for members and admins.
	interface Props {
		/** Where the import lands: the org's global scope or one of its projects (D159). */
		scope: Scope;
		kind: 'dataset' | 'model';
		list: HFImportList;
		/** The folder shown, for datasets. */
		folder?: string;
	}

	let { scope, kind, list, folder = '' }: Props = $props();

	let open = $state(false);

	function started(job: HFImport) {
		list.add(job);
		toast.success(t('imports.importing', { repo: job.repo }));
	}
</script>

<!-- The page's one filled action. "HF" keeps it short; the hover text spells it out. -->
<Button
	variant="quiet"
	size="bar"
	{@attach hint(t('imports.fromHuggingFace'))}
	onclick={() => (open = true)}
	icon="download"
	><span class="max-sm:sr-only">{t('imports.fromHF')}</span>
</Button>
{#if kind === 'dataset'}
	<HFDatasetDialog bind:open {scope} {folder} onstarted={started} />
{:else}
	<HFModelDialog bind:open {scope} onstarted={started} />
{/if}
