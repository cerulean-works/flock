<script lang="ts">
	import { Button, Dialog, FormError, Input, Label, toast } from '@cerulean-works/ui';
	import { goto } from '$app/navigation';
	import Message from '#lib/components/Message.svelte';
	import { t } from '#lib/i18n/index.ts';
	import { evalsHref, type Board } from '#lib/leaderboard.ts';

	/**
	 * A named board's form (041): its name, the suite whose columns it shows and the key column
	 * that orders it. A new board opens once made. An existing one keeps its name: runs' configs
	 * name it.
	 */
	interface Props {
		open: boolean;
		org: string;
		/** The page's board: its named board is the one edited, its suites the ones offered. */
		board: Board;
		/** Edits the page's named board; makes a new one when false. */
		edit?: boolean;
	}

	let { open = $bindable(), org, board, edit = false }: Props = $props();

	const current = $derived(edit ? board.board : null);
	// Read again each time it opens: a form left or saved doesn't keep what was typed.
	let name = $derived.by(() => (void open, current?.name ?? ''));
	let suite = $derived.by(() => (void open, current?.suite ?? ''));
	let key = $derived.by(() => (void open, current?.key ?? ''));
	let pending = $state(false);
	let failed = $state<string | null>(null);

	// The tiers have no score of their own, so no run lists them among its scored suites.
	const suites = $derived([...new Set(['decide', 'report', ...Object.keys(board.suites)])].sort());

	async function save(e: SubmitEvent) {
		e.preventDefault();
		// Saving is one request for a new board and a changed one, so a taken name is refused here:
		// it would change someone's board.
		if (!current && board.boards.some((b) => b.name === name)) {
			failed = t('leaderboard.nameTaken', { name });
			return;
		}
		pending = true;
		failed = null;
		try {
			const res = await fetch(
				`/api/orgs/${encodeURIComponent(org)}/leaderboard/boards/${encodeURIComponent(name)}`,
				{
					method: 'PUT',
					headers: { 'content-type': 'application/json' },
					body: JSON.stringify({ suite, key })
				}
			);
			if (!res.ok)
				throw new Error(
					res.status === 422
						? t('leaderboard.nameRules')
						: t('evals.flockResponded', { status: res.status })
				);
			open = false;
			toast.success(
				current ? t('leaderboard.saved', { name }) : t('leaderboard.created', { name })
			);
			await goto(evalsHref(org, name), { invalidateAll: true });
		} catch (e) {
			failed = (e as Error).message;
		} finally {
			pending = false;
		}
	}
</script>

<Dialog.Root bind:open onOpenChange={(o) => o || (failed = null)}>
	<Dialog.Content class="sm:max-w-md">
		<Dialog.Header>
			<Dialog.Title>{current ? t('leaderboard.edit') : t('leaderboard.new')}</Dialog.Title>
			<Dialog.Description>
				<Message text={t('leaderboard.joins')}>
					{#snippet code(inner)}<code>{inner}</code>{/snippet}
				</Message>
			</Dialog.Description>
		</Dialog.Header>
		<form class="grid gap-4" onsubmit={save}>
			<div class="grid gap-2">
				<Label for="board-name">{t('common.name')}</Label>
				<Input
					id="board-name"
					bind:value={name}
					placeholder={t('leaderboard.example', { name: 'canary' })}
					autocomplete="off"
					spellcheck="false"
					required
					maxlength={64}
					pattern="[a-z0-9][a-z0-9._\-]*"
					readonly={!!current}
				/>
			</div>
			<div class="grid gap-2">
				<Label for="board-suite">{t('evals.suite')}</Label>
				<Input
					id="board-suite"
					bind:value={suite}
					list="board-suites"
					placeholder={t('leaderboard.example', { name: 'report' })}
					autocomplete="off"
					spellcheck="false"
					required
				/>
				<p class="text-small text-muted-foreground">{t('leaderboard.suiteHelp')}</p>
			</div>
			<div class="grid gap-2">
				<Label for="board-key">{t('leaderboard.keyColumn')}</Label>
				<Input
					id="board-key"
					bind:value={key}
					list="board-suites"
					placeholder={t('leaderboard.example', { name: 'report:en' })}
					autocomplete="off"
					spellcheck="false"
					required
				/>
				<p class="text-small text-muted-foreground">
					{t('leaderboard.keyColumnHelp')}
				</p>
			</div>
			<datalist id="board-suites">
				{#each suites as name (name)}
					<option value={name}></option>
				{/each}
			</datalist>
			<FormError error={failed} />
			<Dialog.Footer>
				<Dialog.Close>{t('common.cancel')}</Dialog.Close>
				<Button variant="primary" type="submit" {pending}>
					{current ? t('common.save') : t('leaderboard.create')}
				</Button>
			</Dialog.Footer>
		</form>
	</Dialog.Content>
</Dialog.Root>
