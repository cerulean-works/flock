<script lang="ts">
	import { DataTable, Icon, hint, type DataTableColumn } from '@cerulean-works/ui';
	import type { Scope } from '#lib/scope.ts';
	import { folderHref } from '#lib/models.ts';
	import type { ModelVersionDetail } from '#lib/types.ts';
	import { bytes } from '#lib/utils.ts';

	let { scope, version }: { scope: Scope; version: ModelVersionDetail } = $props();

	type File = ModelVersionDetail['files'][number];
	const columns: DataTableColumn<File>[] = [
		{ id: 'path', label: 'Path', value: (f) => f.path, hideable: false },
		{ id: 'sha256', label: 'sha256', value: (f) => f.sha256, cell: sha, from: 'lg' },
		{ id: 'size', label: 'Size', value: (f) => f.size, format: (f) => bytes(f.size), align: 'end' }
	];
</script>

{#snippet sha(file: File)}
	<span class="font-mono text-small text-muted-foreground" {@attach hint(file.sha256)}
		>{file.sha256.slice(0, 12)}</span
	>
{/snippet}

{#snippet lead()}<Icon name="file" />{/snippet}

<!-- Each row opens the file in Storage. -->
<DataTable
	{columns}
	rows={version.files}
	key={(f) => f.path}
	href={(f) => folderHref(scope.org, `${version.prefix}${f.path}`)}
	{lead}
	dense
	label="Files"
/>
