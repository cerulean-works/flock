<script lang="ts">
	import { Button, Checkbox, Dialog, FormError, Input, Label } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import type { Scope } from '#lib/scope.ts';
	import { HFError, defaultModelName, hfApi, hfCall, repoError } from '#lib/hf.ts';
	import { tagError } from '#lib/models.ts';
	import type { HFImport } from '#lib/types.ts';
	import { parseTags } from '#lib/utils.ts';
	import CodeSample from '../CodeSample.svelte';

	// Asks for a model on the Hub and the version to make of it (D124). The API checks the rest
	// before it starts.
	interface Props {
		open: boolean;
		/** Where the import lands (D159). */
		scope: Scope;
		onstarted: (job: HFImport) => void;
	}

	let { open = $bindable(), scope, onstarted }: Props = $props();

	let repo = $state('');
	let revision = $state('main');
	// Follows the repository until it's edited.
	let named = $state<string | null>(null);
	const name = $derived(named ?? defaultModelName(repo));
	let tags = $state('');
	let primary = $state(false);
	let token = $state('');
	let error = $state<string | null>(null);
	let command = $state<string | null>(null);
	let pending = $state(false);

	async function start() {
		const target = repo.trim();
		const tagList = parseTags(tags);
		error =
			repoError(target) ??
			(name ? null : t('imports.modelNameEmpty')) ??
			tagList.map(tagError).find((e) => e !== null) ??
			null;
		if (error) return;
		pending = true;
		command = null;
		try {
			const job = await hfCall<HFImport>(hfApi(scope.org), {
				method: 'POST',
				body: {
					project: scope.project,
					kind: 'model',
					repo: target,
					revision: revision.trim() || 'main',
					name,
					tags: tagList,
					primary,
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
		revision = 'main';
		named = null;
		tags = '';
		primary = false;
		token = '';
		error = null;
		command = null;
	}
</script>

<Dialog.Root bind:open onOpenChangeComplete={(o) => !o && reset()}>
	<Dialog.Content class="sm:max-w-lg">
		<Dialog.Header>
			<Dialog.Title>{t('imports.model')}</Dialog.Title>
		</Dialog.Header>
		<form
			class="grid gap-4"
			onsubmit={(e) => {
				e.preventDefault();
				void start();
			}}
		>
			<div class="grid gap-2">
				<Label for="hf-model-repo">{t('imports.repository')}</Label>
				<Input
					id="hf-model-repo"
					class="font-mono text-body"
					placeholder={t('datasets.example', { example: 'Qwen/Qwen3-0.6B' })}
					bind:value={repo}
					disabled={pending}
					autocomplete="off"
					spellcheck="false"
				/>
			</div>
			<div class="grid gap-4 sm:grid-cols-2">
				<div class="grid gap-2">
					<Label for="hf-model-revision">{t('imports.revision')}</Label>
					<Input
						id="hf-model-revision"
						class="font-mono text-body"
						placeholder={t('datasets.example', { example: 'main' })}
						bind:value={revision}
						disabled={pending}
						autocomplete="off"
						spellcheck="false"
					/>
				</div>
				<div class="grid gap-2">
					<Label for="hf-model-name">{t('imports.modelName')}</Label>
					<Input
						id="hf-model-name"
						class="font-mono text-body"
						placeholder={t('datasets.example', { example: 'qwen3-0.6b' })}
						value={name}
						oninput={(e) => (named = e.currentTarget.value.trim())}
						disabled={pending}
						autocomplete="off"
						spellcheck="false"
					/>
				</div>
			</div>
			<div class="grid gap-2">
				<Label for="hf-model-tags">{t('common.tags')}</Label>
				<Input
					id="hf-model-tags"
					placeholder={t('datasets.example', { example: 'base, imported' })}
					bind:value={tags}
					disabled={pending}
					autocomplete="off"
					spellcheck="false"
				/>
			</div>
			<div class="flex items-center gap-2.5">
				<Checkbox id="hf-model-primary" bind:checked={primary} disabled={pending} />
				<Label for="hf-model-primary" class="font-normal">{t('imports.makePrimary')}</Label>
			</div>
			<div class="grid gap-2">
				<Label for="hf-model-token">{t('imports.accessToken')}</Label>
				<Input
					id="hf-model-token"
					type="password"
					placeholder={t('datasets.example', { example: 'hf_…' })}
					bind:value={token}
					disabled={pending}
					autocomplete="off"
				/>
				<p class="text-small text-muted-foreground">
					{t('imports.modelTokenHint')}
				</p>
			</div>
			<FormError {error} />
			{#if command}<CodeSample lang="bash" code={command} />{/if}
			<Dialog.Footer>
				<Button type="button" variant="outline" disabled={pending} onclick={() => (open = false)}>
					{t('common.cancel')}
				</Button>
				<Button variant="primary" type="submit" {pending}>{t('imports.import')}</Button>
			</Dialog.Footer>
		</form>
	</Dialog.Content>
</Dialog.Root>
