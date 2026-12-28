<script lang="ts">
	import { Button, Checkbox, Dialog, FormError, Input, Label } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import type { Scope } from '#lib/scope.ts';
	import { pathError } from '#lib/datasets.ts';
	import {
		HFError,
		type SplitChoice,
		chosenConfigs,
		chosenSize,
		datasetCommand,
		defaultFolder,
		hfApi,
		hfCall,
		repoError
	} from '#lib/hf.ts';
	import type { HFDatasetPreview, HFImport } from '#lib/types.ts';
	import { bytes } from '#lib/utils.ts';
	import CodeSample from '../CodeSample.svelte';

	// Asks for a dataset on the Hub, then the configs and splits to import and the folder to
	// write to (D124, D129).
	interface Props {
		open: boolean;
		/** Where the import lands (D159). */
		scope: Scope;
		/** The folder shown, where the dataset lands by default. */
		folder: string;
		onstarted: (job: HFImport) => void;
	}

	let { open = $bindable(), scope, folder, onstarted }: Props = $props();

	type Config = HFDatasetPreview['configs'][number];

	let repo = $state('');
	let token = $state('');
	let preview = $state<HFDatasetPreview | null>(null);
	let choice = $state<SplitChoice>({});
	let dest = $state('');
	let error = $state<string | null>(null);
	let command = $state<string | null>(null);
	let pending = $state(false);

	const configs = $derived(preview?.configs ?? []);
	const several = $derived(configs.length > 1);
	const chosen = $derived(chosenConfigs(configs, choice));
	const empty = $derived(!Object.keys(chosen).length);
	const size = $derived(chosenSize(configs, choice));
	const tooLarge = $derived(!!preview && size > preview.max_bytes);
	const shownCommand = $derived(
		command ??
			(tooLarge && !empty
				? datasetCommand(scope, preview?.repo ?? repo, dest.trim(), chosen)
				: null)
	);

	const allSplits = (config: Config) => config.splits?.map((s) => s.name) ?? null;
	const picked = (config: Config): string[] => choice[config.name] ?? [];
	const whole = (config: Config) =>
		config.name in choice &&
		(choice[config.name] === null || picked(config).length === (config.splits?.length ?? 0));

	function setConfig(config: Config, on: boolean) {
		const next = { ...choice };
		if (on) next[config.name] = allSplits(config);
		else delete next[config.name];
		choice = next;
		command = null;
	}

	function setSplit(config: Config, split: string, on: boolean) {
		const was = picked(config);
		const names = (allSplits(config) ?? []).filter((n) => (n === split ? on : was.includes(n)));
		const next = { ...choice };
		if (names.length) next[config.name] = names;
		else delete next[config.name];
		choice = next;
		command = null;
	}

	async function lookUp() {
		const target = repo.trim();
		error = repoError(target);
		if (error) return;
		pending = true;
		try {
			const found = await hfCall<HFDatasetPreview>(
				hfApi(scope.org, 'preview', { kind: 'dataset', repo: target }),
				{ token: token.trim() || undefined }
			);
			preview = found;
			const first = found.configs.find((c) => c.name === found.default_config) ?? found.configs[0];
			choice = first ? { [first.name]: allSplits(first) } : {};
			dest = defaultFolder(folder, target);
		} catch (e) {
			error = (e as Error).message;
		} finally {
			pending = false;
		}
	}

	async function start() {
		if (!preview || empty) return;
		const target = dest.trim();
		error = pathError(target);
		if (error) return;
		pending = true;
		command = null;
		try {
			const job = await hfCall<HFImport>(hfApi(scope.org), {
				method: 'POST',
				body: {
					project: scope.project,
					kind: 'dataset',
					repo: preview.repo,
					configs: chosen,
					dest: target,
					token: token.trim() || null
				}
			});
			onstarted(job);
			open = false;
		} catch (e) {
			error = (e as Error).message;
			command = e instanceof HFError ? e.command : null;
		} finally {
			pending = false;
		}
	}

	function reset() {
		repo = '';
		token = '';
		preview = null;
		choice = {};
		dest = '';
		error = null;
		command = null;
	}
</script>

<Dialog.Root bind:open onOpenChangeComplete={(o) => !o && reset()}>
	<Dialog.Content class="max-h-[calc(100dvh-2rem)] overflow-y-auto sm:max-w-lg">
		<Dialog.Header>
			<Dialog.Title>{t('imports.dataset')}</Dialog.Title>
		</Dialog.Header>
		<form
			class="grid gap-4"
			onsubmit={(e) => {
				e.preventDefault();
				void (preview ? start() : lookUp());
			}}
		>
			<div class="grid gap-2">
				<Label for="hf-dataset-repo">{t('imports.repository')}</Label>
				<div class="flex gap-2">
					<Input
						id="hf-dataset-repo"
						class="font-mono text-body"
						placeholder={t('datasets.example', { example: 'HuggingFaceFW/fineweb-edu' })}
						bind:value={repo}
						disabled={pending || !!preview}
						autocomplete="off"
						spellcheck="false"
					/>
					{#if preview}
						<Button type="button" variant="outline" disabled={pending} onclick={() => reset()}>
							{t('imports.change')}
						</Button>
					{/if}
				</div>
			</div>
			{#if !preview}
				<div class="grid gap-2">
					<Label for="hf-dataset-token">{t('imports.accessToken')}</Label>
					<Input
						id="hf-dataset-token"
						type="password"
						placeholder={t('datasets.example', { example: 'hf_…' })}
						bind:value={token}
						disabled={pending}
						autocomplete="off"
					/>
					<p class="text-small text-muted-foreground">
						{t('imports.datasetTokenHint')}
					</p>
				</div>
			{:else}
				<fieldset class="grid gap-2">
					<legend class="mb-2 text-body font-medium"
						>{several ? t('imports.configsAndSplits') : t('imports.splits')}</legend
					>
					<div class="-mr-2 grid max-h-72 gap-2 overflow-y-auto overscroll-contain pr-2">
						{#each configs as config (config.name)}
							{#if several}
								<div class="flex items-center gap-2.5">
									<Checkbox
										id="hf-config-{config.name}"
										checked={whole(config)}
										indeterminate={config.name in choice && !whole(config)}
										onCheckedChange={(on) => setConfig(config, on)}
									/>
									<Label for="hf-config-{config.name}" class="flex-1">{config.name}</Label>
									<span class="text-small text-muted-foreground tabular-nums">
										{config.size ? bytes(config.size) : ''}
									</span>
								</div>
							{/if}
							{#each config.splits ?? [] as split (split.name)}
								<div class={['flex items-center gap-2.5', several && 'pl-6.5']}>
									<Checkbox
										id="hf-split-{config.name}-{split.name}"
										aria-label={several
											? t('imports.splitOf', { split: split.name, config: config.name })
											: undefined}
										checked={picked(config).includes(split.name)}
										onCheckedChange={(on) => setSplit(config, split.name, on)}
									/>
									<Label for="hf-split-{config.name}-{split.name}" class="flex-1 font-normal">
										{split.name}
									</Label>
									<span class="text-small text-muted-foreground tabular-nums">
										{split.size === null ? '' : bytes(split.size)}
									</span>
								</div>
							{/each}
						{/each}
					</div>
				</fieldset>
				<div class="grid gap-2">
					<Label for="hf-dataset-dest">{t('datasets.folder')}</Label>
					<Input
						id="hf-dataset-dest"
						class="font-mono text-body"
						placeholder={t('datasets.example', { example: 'web/fineweb-edu' })}
						bind:value={dest}
						disabled={pending}
						autocomplete="off"
						spellcheck="false"
					/>
				</div>
				{#if tooLarge && !command}
					<p class="text-body">
						{t('imports.tooLarge', { size: bytes(size), max: bytes(preview.max_bytes) })}
					</p>
				{/if}
			{/if}
			<FormError {error} />
			{#if shownCommand}<CodeSample lang="bash" code={shownCommand} />{/if}
			<Dialog.Footer>
				<Button type="button" variant="outline" disabled={pending} onclick={() => (open = false)}>
					{t('common.cancel')}
				</Button>
				<Button
					variant="primary"
					type="submit"
					disabled={pending || (!!preview && (tooLarge || empty))}
					{pending}
				>
					{preview ? t('imports.import') : t('imports.continue')}
				</Button>
			</Dialog.Footer>
		</form>
	</Dialog.Content>
</Dialog.Root>
