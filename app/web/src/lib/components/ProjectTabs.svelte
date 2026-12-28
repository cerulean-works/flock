<script lang="ts">
	import { Button } from '@cerulean-works/ui';
	import { datasetsHref } from '#lib/datasets.ts';
	import { t } from '#lib/i18n/index.ts';
	import { modelsHref } from '#lib/models.ts';
	import { projectHref } from '#lib/workspace/url.ts';

	interface Props {
		entity: string;
		project: string;
		/** The tab shown. */
		current: 'runs' | 'datasets' | 'models';
	}

	let { entity, project, current }: Props = $props();

	const scope = $derived({ org: entity, project });
	const items = $derived([
		{
			value: 'runs',
			label: t('common.runs'),
			href: projectHref(entity, project),
			icon: 'activity'
		},
		{ value: 'datasets', label: t('common.datasets'), href: datasetsHref(scope), icon: 'database' },
		{ value: 'models', label: t('common.models'), href: modelsHref(scope), icon: 'box' }
	] as const);
</script>

<!-- A project's runs, datasets and models (D169). The pages show it to the org's members when
     Flock has S3 storage, since outsiders never see a project's datasets and models (D165). -->
<nav class="flex items-center gap-0.5" aria-label={t('common.project')}>
	{#each items as { value, label, href, icon } (value)}
		<Button
			variant={value === current ? 'quiet-on' : 'quiet'}
			size="bar"
			{icon}
			{href}
			aria-current={value === current ? 'page' : undefined}
		>
			{label}
		</Button>
	{/each}
</nav>
