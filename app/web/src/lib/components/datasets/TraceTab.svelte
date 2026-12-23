<script lang="ts">
	import { Button, Icon, StateMark } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import { SvelteSet } from 'svelte/reactivity';
	import Skeleton from '#lib/components/Skeleton.svelte';
	import { datasetCall, datasetsApi } from '#lib/datasets.ts';
	import type { Scope } from '#lib/scope.ts';
	import {
		type Call,
		type Message,
		type Score,
		type Trace,
		outcome,
		pairOf,
		scoresPath,
		tone,
		traceIdOf,
		traceOf,
		withheld,
		words
	} from '#lib/traces.ts';
	import type { FoundRows } from '#lib/types.ts';

	interface Props {
		scope: Scope;
		/** The dataset of calls, and the version of it shown. */
		path: string;
		version: number;
		/** The trace to show, as it was typed: its id, or its run and seed; null before one is. */
		search: string | null;
		/** The trace once read (bindable), for the page's properties pane. */
		trace: Trace | null;
	}

	let { scope, path, version, search, trace = $bindable() }: Props = $props();

	let failed = $state<string | null>(null);
	/** Whether rows newer than the index are in: the trace may gain some until they are. */
	let newest = $state<'reading' | 'read' | 'failed'>('reading');
	let unreadVerdicts = $state(false);

	async function read(text: string, indexed_only: boolean, signal: AbortSignal) {
		const id = await traceIdOf(text);
		const find = (query: { path: string; version?: number }) =>
			datasetCall<FoundRows>(
				datasetsApi(scope, 'find', {
					...query,
					column: 'trace_id',
					value: id,
					indexed_only: String(indexed_only)
				}),
				{ signal }
			);
		const [calls, scores] = await Promise.all([
			find({ path, version }),
			// Calls whose verdicts can't be read, whatever the reason, still show.
			find({ path: scoresPath(path) }).catch((e: unknown) => {
				if (signal.aborted) throw e;
				return null;
			})
		]);
		return { id, calls, scores };
	}

	$effect(() => {
		trace = null;
		if (!search) return;
		const controller = new AbortController();
		const { signal } = controller;
		// The index answers in a second or two; the rows it doesn't cover yet can take twenty.
		const known = read(search, true, signal)
			.then(({ id, calls, scores }) => {
				const found = calls.rows.length || scores?.rows.length;
				if (!signal.aborted && newest !== 'read' && found)
					trace = traceOf(id, calls, scores, false);
				return scores;
			})
			.catch(() => null); // the whole read says what is wrong
		read(search, false, signal)
			.then(async ({ id, calls, scores }) => {
				// Verdicts the index knew stay when the whole read of them fails.
				const verdicts = scores ?? (await known);
				if (signal.aborted) return;
				newest = 'read';
				unreadVerdicts = !scores;
				trace = traceOf(id, calls, verdicts, !!scores);
			})
			.catch(async (e: Error) => {
				await known;
				if (signal.aborted) return;
				newest = 'failed';
				if (!trace) failed = e.message;
			});
		return () => controller.abort();
	});

	interface Group {
		/** The output's format, or what else it is on, when the trace has more than one. */
		title: string | null;
		/** The verdicts are on a call that isn't shown, such as one newer than this version. */
		missing: boolean;
		admission: Score | undefined;
		scores: Score[];
	}

	const formatOf = (call: Call) => String(call.provenance.format ?? words(call.name));
	/** The calls whose output has a verdict: what the trace was for. */
	const outputs = $derived(
		trace?.calls.filter((call) => trace!.scores.some((s) => s.callId === call.id)) ?? []
	);
	/** The verdicts by the output they are on, then the whole trace's, then those on calls that
	 * aren't shown. */
	const groups = $derived.by(() => {
		const group = (title: string | null, scores: Score[], missing = false): Group => ({
			title,
			missing,
			admission: scores.findLast((s) => s.name === 'admit'),
			scores
		});
		const scores = trace?.scores ?? [];
		const whole = scores.filter((s) => s.callId === null);
		const missing = scores.filter(
			(s) => s.callId !== null && !outputs.some((c) => c.id === s.callId)
		);
		const several = outputs.length + (whole.length ? 1 : 0) > 1;
		const all = outputs.map((call) =>
			group(
				several ? formatOf(call) : null,
				scores.filter((s) => s.callId === call.id)
			)
		);
		if (whole.length) all.push(group(several ? t('traces.whole') : null, whole));
		if (missing.length) all.push(group(t('traces.callNotShown'), missing, true));
		return all;
	});

	const reasons = $derived(trace ? withheld(trace) : []);
	/** The reasons the reader opened the text over: another one asks again. */
	let agreed = $state<string[]>([]);
	const hidden = $derived(reasons.some((r) => !agreed.includes(r)));
	/** Prompts and verdicts turned over, by id: an output's prompt starts open, the rest closed. */
	const turned = new SvelteSet<string>();
	const turn = (id: string) => turned.delete(id) || turned.add(id);
	const tokens = (n: number | null) => (n === null ? '?' : n.toLocaleString('en-US'));

	/** JSON laid out to read, or null for prose. */
	function json(content: string): string | null {
		if (!/^\s*[[{]/.test(content)) return null;
		try {
			return JSON.stringify(JSON.parse(content), null, 2);
		} catch {
			return null;
		}
	}
</script>

{#snippet code(text: string)}
	<pre class="max-w-190 font-mono text-small wrap-anywhere whitespace-pre-wrap">{text}</pre>
{/snippet}

{#snippet body(messages: Message[])}
	{#each messages as message, i (i)}
		{@const laid = json(message.content)}
		{#if laid}
			{@render code(laid)}
		{:else}
			<p class="max-w-190 text-large wrap-anywhere whitespace-pre-wrap">{message.content}</p>
		{/if}
	{/each}
{/snippet}

{#snippet chevron(open: boolean)}
	<Icon name={open ? 'chevron-down' : 'chevron-right'} size="xs" class="flex-none" />
{/snippet}

{#if failed}
	<p class="px-5 pt-5 text-body text-destructive" role="alert">{failed}</p>
{:else if !search}
	<p class="px-5 pt-5 text-body text-muted-foreground">
		{t('traces.searchHint')}
	</p>
{:else if !trace}
	<div class="px-5 pt-5"><Skeleton count={10} /></div>
{:else if !trace.calls.length && !trace.scores.length}
	<p class="px-5 pt-5 text-body text-muted-foreground">
		{t('traces.notFound', { search })}
		{#if !pairOf(search)}{t('traces.needsRun')}{/if}
	</p>
{:else}
	<div class="divide-y divide-divider">
		<div class="grid gap-1 px-5 py-3">
			{#each groups as group, i (i)}
				{#if group.admission ? !group.missing : outputs.length && !group.missing}
					<div class="flex items-baseline gap-3 text-large font-medium">
						<StateMark
							class={group.admission ? 'text-large text-foreground' : 'text-large'}
							state={group.admission ? tone(group.admission) : 'idle'}
							label={group.admission ? outcome(group.admission) : t('traces.noAdmission')}
						/>
						{#if group.title}
							<span class="text-body font-normal text-muted-foreground">{group.title}</span>
						{/if}
					</div>
				{/if}
			{/each}
			{#if !groups.some((g) => !g.missing)}
				<StateMark
					class="text-large font-medium"
					state="idle"
					label={unreadVerdicts ? t('traces.verdictsNotRead') : t('traces.noVerdict')}
				/>
			{/if}
			{#if reasons.length}
				<p class="text-body text-muted-foreground">
					{t('traces.reasons', { reasons })}
					<Button
						variant="link"
						class="ml-2 font-normal"
						onclick={() => (agreed = hidden ? reasons : [])}
						>{hidden ? t('common.show') : t('common.hide')}</Button
					>
				</p>
			{/if}
			{#if newest !== 'read'}
				<p class="text-small text-muted-foreground" role="status">
					{newest === 'reading' ? t('traces.readingNewest') : t('traces.newestUnread')}
				</p>
			{/if}
			{#if unreadVerdicts}
				<p class="text-small text-muted-foreground">{t('traces.newestVerdictsUnread')}</p>
			{/if}
			{#if trace.more}
				<p class="text-small text-muted-foreground">{t('traces.moreRows')}</p>
			{/if}
		</div>

		{#each trace.calls as call (call.id)}
			{@const shown = outputs.includes(call) !== turned.has(call.id)}
			{@const used = { input: tokens(call.inputTokens), output: tokens(call.outputTokens) }}
			<section class="px-5 pb-4" aria-label={words(call.name)}>
				<div class="flex items-baseline gap-x-2 pt-3">
					<h2 class="flex-none text-body font-medium">
						{words(call.name)}{outputs.length > 1 && call.provenance.format
							? `, ${call.provenance.format}`
							: ''}
					</h2>
					<p class="flex min-w-0 gap-2 text-small text-muted-foreground tabular-nums">
						<span class="truncate">{call.model}</span>
						<span class="flex-none">
							{call.finish === 'stop'
								? t('traces.tokensInOut', used)
								: t('traces.tokensFinish', { ...used, finish: call.finish })}
						</span>
					</p>
					{#if !hidden}
						<button
							class="-my-1 flex h-7 flex-none items-center gap-1 self-center text-small text-muted-foreground hover:text-foreground"
							aria-expanded={shown}
							onclick={() => turn(call.id)}
						>
							{t('traces.prompt')}
							{@render chevron(shown)}
						</button>
					{/if}
				</div>
				{#if !hidden}
					<div class="pt-1">
						{#if shown}
							{@render body(call.input)}
							<h3 class="pt-3 pb-1 text-small font-medium text-muted-foreground">
								{t('traces.answer')}
							</h3>
						{/if}
						{@render body(call.output)}
					</div>
				{/if}
			</section>
		{/each}

		{#if trace.scores.length}
			<section class="px-5 pb-4" aria-label={t('traces.checks')}>
				<h2 class="pt-3 pb-1 text-body font-medium">{t('traces.checks')}</h2>
				<div class="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-7">
					{#each groups as group, i (i)}
						{#if group.title}
							<h3 class="col-span-full pt-3 pb-1 text-small font-medium text-muted-foreground">
								{group.title}
							</h3>
						{/if}
						{#each group.scores as score (score.id)}
							{@const shown = !hidden && turned.has(score.id)}
							<button
								class="col-span-full -mx-2 grid grid-cols-subgrid rounded-md px-2 py-1 text-left text-body enabled:hover:bg-muted/60"
								aria-expanded={shown}
								disabled={hidden}
								onclick={() => turn(score.id)}
							>
								<StateMark state={tone(score)} label={words(score.name)} />
								<span class="flex min-w-0 items-center gap-1.5 text-muted-foreground">
									<span class={['truncate', score.passed === false && 'text-foreground']}>
										{outcome(score)}
									</span>
									{#if !hidden}{@render chevron(shown)}{/if}
								</span>
							</button>
							{#if shown}
								<div class="col-span-full pb-2 pl-3.5">
									{@render code(JSON.stringify(score.details, null, 2))}
								</div>
							{/if}
						{/each}
					{/each}
				</div>
			</section>
		{/if}
	</div>
{/if}
