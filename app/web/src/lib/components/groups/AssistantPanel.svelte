<script lang="ts" module>
	import type { AssistAction, Reading } from '#lib/groups.ts';
	import type { Prompt } from './editor.ts';

	/** One line of the assistant's thread (D224). */
	export type Entry =
		| { kind: 'request'; text: string }
		| {
				kind: 'action';
				action: AssistAction;
				/** What it did, e.g. "21 runs match". */
				result: string;
				undone: boolean;
		  }
		/** A tick by hand, logged in the same thread. */
		| { kind: 'manual'; text: string }
		| { kind: 'error'; text: string };
</script>

<script lang="ts">
	import { Button, DropdownMenu, Icon, hint } from '@cerulean-works/ui';
	import { tick } from 'svelte';
	import { page } from '$app/state';
	import ResizeHandle from '#lib/components/ResizeHandle.svelte';
	import { bestLabel, displayKey } from '#lib/groups.ts';
	import { t } from '#lib/i18n/index.ts';
	import { ASSISTANT_W, saveWidth } from '#lib/widths.ts';
	import { opLabel, UNARY, type RunCondition } from '#lib/workspace/filters.ts';

	/**
	 * The assistant on the create and edit page (D224). A request comes back as one action
	 * card: **Set filters** with chips, **Added by hand** or **Dropped** with run names, **Set
	 * best by**, or **Nothing changed**, each with **Undo**. A chip picked with less than 0.8
	 * shows its probability, and lists the other readings. The model never asks anything back,
	 * so there's nothing to answer here.
	 */

	interface Props {
		entries: Entry[];
		pending: boolean;
		/** Sends a request; `shown` is how the thread writes it, when not as it's sent. */
		onsend: (text: string, shown?: string) => void;
		/** Undo the action at `index` of `entries`. */
		onundo: (index: number) => void;
		/** Use another reading of the condition at `condition` of the action at `index`. */
		onpick: (index: number, condition: number, reading: Reading) => void;
		/** What the empty thread offers to ask; a click sends it. */
		suggestions: Prompt[];
	}

	let { entries, pending, onsend, onundo, onpick, suggestions }: Props = $props();

	/** Dragged from its left edge, and kept in a cookie like the sidebar's width. */
	let width = $state<number>(page.data.shell?.assistantW ?? ASSISTANT_W.initial);

	let text = $state('');
	let thread = $state<HTMLElement>();

	/** Below this, a chip shows how likely its reading was (D224). */
	const SURE = 0.8;

	function send(e: SubmitEvent) {
		e.preventDefault();
		const request = text.trim();
		if (!request || pending) return;
		text = '';
		onsend(request);
	}

	// The thread follows its newest line.
	$effect(() => {
		void entries.length;
		void tick().then(() => thread?.scrollTo({ top: thread.scrollHeight }));
	});

	const conditionText = (c: RunCondition) =>
		`${displayKey(c.key)} ${opLabel(c.op)}${UNARY.has(c.op) ? '' : ` ${String(c.value)}`}`;
	const pct = (p: number) => `${Math.round(p * 100)}%`;

	const TITLES: Record<AssistAction['type'], string> = {
		filter: t('groups.didFilter'),
		add_runs: t('groups.didAdd'),
		drop_runs: t('groups.didDrop'),
		set_best: t('groups.didSetBest'),
		none: t('groups.didNothing')
	};
	const DOTS: Record<AssistAction['type'], string> = {
		filter: 'bg-state-running',
		add_runs: 'bg-state-finished',
		drop_runs: 'bg-faint',
		set_best: 'bg-state-running',
		none: 'bg-faint'
	};
	const CHIPS: Record<AssistAction['type'], string> = {
		filter: 'bg-state-running/12 text-deep',
		add_runs: 'bg-state-finished/12 text-state-finished',
		drop_runs: 'bg-muted text-muted-foreground line-through',
		set_best: 'bg-state-running/12 text-deep',
		none: ''
	};
</script>

<aside
	class="relative flex flex-none flex-col border-l border-divider bg-card/50 max-lg:hidden"
	style:width="{width}px"
	aria-label={t('groups.assistant')}
>
	<ResizeHandle
		edge="left"
		value={width}
		bounds={ASSISTANT_W}
		label={t('groups.resizeAssistant')}
		onresize={(px) => (width = px)}
		oncommit={(px) => saveWidth(ASSISTANT_W, px)}
	/>
	<div
		class="grid min-h-0 flex-1 content-start gap-2.5 overflow-y-auto px-5 py-3 text-body"
		bind:this={thread}
	>
		{#each entries as entry, i (i)}
			{#if entry.kind === 'request'}
				<div class="ml-8 justify-self-end rounded-lg bg-secondary px-3 py-2">{entry.text}</div>
			{:else if entry.kind === 'manual'}
				<div class="flex items-center gap-1.5 px-1 text-small text-muted-foreground">
					<Icon name="minus" size="xs" />{entry.text}
				</div>
			{:else if entry.kind === 'error'}
				<div class="px-1 text-small text-destructive">{entry.text}</div>
			{:else}
				{@const a = entry.action}
				<div class={['grid gap-2 px-1 py-1.5', entry.undone && 'opacity-60']}>
					<div class="flex items-center gap-2 font-medium">
						<span class={['size-1.5 rounded-full', DOTS[a.type]]}></span>
						{TITLES[a.type]}
						{#if entry.undone}
							<span class="text-small font-normal text-muted-foreground">{t('groups.undone')}</span>
						{:else if a.type !== 'none'}
							<Button
								variant="ghost"
								size="xs"
								class="ml-auto text-muted-foreground"
								onclick={() => onundo(i)}
							>
								{t('common.undo')}
							</Button>
						{/if}
					</div>
					{#if a.type === 'filter' && a.conditions.length}
						<div class="flex flex-wrap gap-1.5">
							{#each a.conditions as c, k (k)}
								{#if c.alternatives.length && !entry.undone}
									<DropdownMenu.Root>
										<DropdownMenu.Trigger
											variant="ghost"
											size="xs"
											class="h-auto rounded-md py-0.5 font-mono font-normal hover:brightness-95 {CHIPS.filter}"
											{@attach hint(t('groups.otherReadingsHint'))}
										>
											{conditionText(c)}
											{#if c.probability < SURE}
												<span class="font-sans text-micro text-muted-foreground"
													>{pct(c.probability)}</span
												>
											{/if}
											<Icon name="chevron-down" size="xs" class="text-muted-foreground" />
										</DropdownMenu.Trigger>
										<DropdownMenu.Content align="start" class="w-64">
											<DropdownMenu.Group>
												<DropdownMenu.GroupHeading
													>{t('groups.otherReadings')}</DropdownMenu.GroupHeading
												>
												{#each c.alternatives as alt, j (j)}
													<DropdownMenu.Item onSelect={() => onpick(i, k, alt)}>
														<span class="flex items-center gap-2">
															<span class="min-w-0 flex-1 truncate font-mono text-small">
																{conditionText(alt)}
															</span>
															<span class="text-small text-muted-foreground"
																>{pct(alt.probability)}</span
															>
														</span>
													</DropdownMenu.Item>
												{/each}
											</DropdownMenu.Group>
										</DropdownMenu.Content>
									</DropdownMenu.Root>
								{:else}
									<span class={['rounded-md px-1.5 py-0.5 font-mono text-small', CHIPS.filter]}>
										{conditionText(c)}
										{#if c.probability < SURE}
											<span class="font-sans text-micro text-muted-foreground"
												>{pct(c.probability)}</span
											>
										{/if}
									</span>
								{/if}
							{/each}
						</div>
					{:else if (a.type === 'add_runs' || a.type === 'drop_runs') && a.runs.length}
						<div class="flex flex-wrap gap-1.5">
							{#each a.runs as r (r.id)}
								<span
									class={['rounded-md px-1.5 py-0.5 text-small', CHIPS[a.type]]}
									{@attach hint(r.id)}
								>
									{r.name}
									{#if r.probability < SURE}
										<span class="text-micro text-muted-foreground no-underline"
											>{pct(r.probability)}</span
										>
									{/if}
								</span>
							{/each}
						</div>
					{:else if a.type === 'set_best' && a.best}
						<div>
							<span class={['rounded-md px-1.5 py-0.5 text-small', CHIPS.set_best]}>
								{bestLabel(a.best.key, a.best.order)}
							</span>
						</div>
					{/if}
					{#if entry.result}
						<span class="text-small text-muted-foreground">{entry.result}</span>
					{/if}
				</div>
			{/if}
		{:else}
			<!-- The empty thread, as a chat's: a few requests to start from, each sent on a click. -->
			<div class="grid gap-2 pt-6">
				{#each suggestions as s (s.value)}
					<Button
						class="h-auto justify-start rounded-lg border-divider px-3 py-2 text-left font-normal whitespace-normal"
						disabled={pending}
						onclick={() => onsend(s.value, s.label)}
					>
						{s.label}
					</Button>
				{/each}
			</div>
		{/each}
		{#if pending}
			<div class="flex items-center gap-1.5 px-1 text-small text-muted-foreground">
				<Icon name="loader-circle" size="sm" class="animate-spin" />
				{t('groups.working')}
			</div>
		{/if}
	</div>
	<form class="flex-none border-t border-divider px-5 py-3" onsubmit={send}>
		<label
			class="flex items-center gap-2 rounded-lg border border-input bg-background py-1 pr-1 pl-3 has-focus-visible:focus-ring"
		>
			<span class="sr-only">{t('groups.askAssistant')}</span>
			<input
				bind:value={text}
				class="min-w-0 flex-1 bg-transparent text-body outline-none placeholder:text-faint"
				placeholder={t('groups.askExample')}
				autocomplete="off"
			/>
			<Button
				variant="primary"
				type="submit"
				size="icon-sm"
				aria-label={t('groups.send')}
				disabled={!text.trim() || pending}
				icon="arrow-up"
			/>
		</label>
	</form>
</aside>
