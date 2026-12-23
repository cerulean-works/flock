<script lang="ts">
	import { Button, Icon, StateMark } from '@cerulean-works/ui';
	import { SvelteSet } from 'svelte/reactivity';
	import Skeleton from '#lib/components/Skeleton.svelte';
	import { DatasetError, datasetCall, datasetsApi } from '#lib/datasets.ts';
	import type { Scope } from '#lib/scope.ts';
	import {
		type Call,
		type Message,
		type Trace,
		outcome,
		scoresPath,
		tone,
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
		/** The trace to show; null before one is asked for. */
		id: string | null;
		/** The trace once read (bindable), for the page's properties pane. */
		trace: Trace | null;
	}

	let { scope, path, version, id, trace = $bindable() }: Props = $props();

	let failed = $state<string | null>(null);
	/** Rows newer than the index are still being read: the trace may gain some. */
	let completing = $state(true);

	async function read(trace_id: string, indexed_only: boolean, signal: AbortSignal) {
		const find = (query: { path: string; version?: number }) =>
			datasetCall<FoundRows>(
				datasetsApi(scope, 'find', {
					...query,
					column: 'trace_id',
					value: trace_id,
					indexed_only: String(indexed_only)
				}),
				{ signal }
			);
		const [calls, scores] = await Promise.all([
			find({ path, version }),
			// Calls kept with no verdicts beside them still show.
			find({ path: scoresPath(path) }).catch((e: unknown) => {
				if (e instanceof DatasetError && e.status === 404) return null;
				throw e;
			})
		]);
		return traceOf(trace_id, calls, scores);
	}

	$effect(() => {
		trace = null;
		if (!id) return;
		const controller = new AbortController();
		const { signal } = controller;
		// The index answers in a second or two; the rows it doesn't cover yet can take twenty.
		const known = read(id, true, signal).then((got) => {
			if (!signal.aborted && completing && (got.calls.length || got.scores.length)) trace = got;
		});
		const whole = read(id, false, signal).then((got) => {
			if (signal.aborted) return;
			completing = false;
			trace = got;
		});
		Promise.all([known, whole]).catch((e: Error) => {
			if (!signal.aborted) failed = e.message;
		});
		return () => controller.abort();
	});

	/** The calls whose output has a verdict: what the trace was for. */
	const outputs = $derived(
		trace?.calls.filter((call) => trace!.scores.some((s) => s.callId === call.id)) ?? []
	);
	const formatOf = (call: Call) => String(call.provenance.format ?? words(call.name));
	const admission = (call: Call) =>
		trace?.scores.findLast((s) => s.callId === call.id && s.name === 'admit');

	const reason = $derived(trace ? withheld(trace) : null);
	let asked = $state(false);
	const hidden = $derived(reason !== null && !asked);
	/** Prompts and verdicts opened, by id; an output's prompt shows from the start. */
	const opened = new SvelteSet<string>();
	const tokens = (n: number | null) => (n === null ? '?' : n.toLocaleString('en-US'));
	const LINK = 'text-link underline-offset-3 hover:underline';
</script>

{#snippet body(messages: Message[])}
	{#if hidden}
		<p class="text-body text-muted-foreground">
			{reason}
			<Button variant="link" class="ml-2 font-normal" onclick={() => (asked = true)}>Show</Button>
		</p>
	{:else}
		{#each messages as message, i (i)}
			<p class="max-w-190 text-large wrap-anywhere whitespace-pre-wrap">{message.content}</p>
		{/each}
	{/if}
{/snippet}

{#snippet heading(text: string)}
	<h3 class="pt-3 pb-1 text-small font-medium text-muted-foreground">{text}</h3>
{/snippet}

{#if failed}
	<p class="px-5 pt-5 text-body text-destructive" role="alert">{failed}</p>
{:else if !id}
	<p class="px-5 pt-5 text-body text-muted-foreground">
		Search for a trace by its id, or by its run and seed.
	</p>
{:else if !trace}
	<div class="px-5 pt-5"><Skeleton count={10} /></div>
{:else if !trace.calls.length && !trace.scores.length}
	<p class="px-5 pt-5 text-body text-muted-foreground">No trace {id} in this version.</p>
{:else}
	<div class="divide-y divide-divider">
		<div class="grid gap-1 px-5 py-3">
			{#each outputs as call (call.id)}
				{@const score = admission(call)}
				<div class="flex items-baseline gap-3 text-large font-medium">
					<StateMark
						class="text-large"
						state={score ? tone(score) : 'idle'}
						label={score ? outcome(score) : 'No admission recorded'}
					/>
					{#if outputs.length > 1}
						<span class="text-body font-normal text-muted-foreground">{formatOf(call)}</span>
					{/if}
				</div>
			{:else}
				<StateMark class="text-large font-medium" state="idle" label="No verdict recorded" />
			{/each}
			{#if completing}
				<p class="text-small text-muted-foreground" role="status">Reading the newest rows…</p>
			{/if}
			{#if trace.more}
				<p class="text-small text-muted-foreground">This trace has more rows than are shown.</p>
			{/if}
		</div>

		{#each trace.calls as call (call.id)}
			{@const shown = outputs.includes(call) || opened.has(call.id)}
			<section class="px-5 pb-4" aria-label={words(call.name)}>
				<div class="flex flex-wrap items-baseline gap-x-2 pt-3">
					<h2 class="text-body font-medium">{words(call.name)}</h2>
					<p class="text-small text-muted-foreground tabular-nums">
						{call.model}, {tokens(call.inputTokens)} in, {tokens(call.outputTokens)} out{call.finish ===
						'stop'
							? ''
							: `, finish ${call.finish}`}
					</p>
					{#if !outputs.includes(call)}
						<button
							class={['text-small', LINK]}
							aria-expanded={shown}
							onclick={() => opened.delete(call.id) || opened.add(call.id)}
						>
							Prompt
						</button>
					{/if}
				</div>
				{#if shown}
					{@render heading('Prompt')}
					{@render body(call.input)}
					{@render heading('Answer')}
				{:else}
					<div class="pt-1"></div>
				{/if}
				{@render body(call.output)}
			</section>
		{/each}

		{#if trace.scores.length}
			<section class="px-5 pb-4" aria-label="Checks">
				<h2 class="pt-3 pb-1 text-body font-medium">Checks</h2>
				<div class="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-7">
					{#each trace.scores as score (score.id)}
						{@const call = outputs.find((c) => c.id === score.callId)}
						<button
							class="col-span-full grid grid-cols-subgrid py-1 text-left text-body hover:bg-muted/60"
							aria-expanded={opened.has(score.id)}
							onclick={() => opened.delete(score.id) || opened.add(score.id)}
						>
							<StateMark state={tone(score)} label={words(score.name)} />
							<span class="flex min-w-0 items-center gap-1.5 text-muted-foreground">
								<span class="truncate">
									{outputs.length > 1 && call ? `${formatOf(call)}: ` : ''}{outcome(score)}
								</span>
								<Icon
									name={opened.has(score.id) ? 'chevron-down' : 'chevron-right'}
									size="xs"
									class="flex-none"
								/>
							</span>
						</button>
						{#if opened.has(score.id)}
							<div class="col-span-full pb-2 pl-3.5">
								{#if hidden}
									{@render body([])}
								{:else}
									<pre
										class="font-mono text-small wrap-anywhere whitespace-pre-wrap">{JSON.stringify(
											score.details,
											null,
											2
										)}</pre>
								{/if}
							</div>
						{/if}
					{/each}
				</div>
			</section>
		{/if}
	</div>
{/if}
