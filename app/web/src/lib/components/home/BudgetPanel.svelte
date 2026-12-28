<script lang="ts">
	import { Button, Icon, Popover, hint } from '@cerulean-works/ui';
	import { page } from '$app/state';
	import Message from '#lib/components/Message.svelte';
	import { t } from '#lib/i18n/index.ts';
	import type { Budget } from '#lib/types.ts';
	import { gpus, hours, money, monthName, shiftMonth } from '#lib/utils.ts';
	import { orgHref, projectHref, runHref, withParam } from '#lib/workspace/url.ts';

	interface Props {
		budget: Budget;
		/** The current UTC month: there's nothing to show after it. */
		thisMonth: string;
		/** Admins set the budget and prices, and manage deleted projects. */
		admin: boolean;
		/** Where it shows: in the header (hidden on phones) or above the feed (phones only). */
		class?: string;
	}

	let { budget, thisMonth, admin, class: className }: Props = $props();

	/** The breakdown lists the costliest projects and runs only. */
	const TOP_PROJECTS = 5;
	const TOP_RUNS = 3;

	const fmt = $derived((v: number) => money(v, budget.currency));

	const used = $derived(budget.budget ? budget.spent / budget.budget : 0);
	const over = $derived(budget.remaining != null && budget.remaining < 0);
	const near = $derived(!over && used >= 0.8);
	// Static class strings, so Tailwind sees each one.
	const tone = $derived(
		over || used >= 1 ? 'bg-state-failed' : near ? 'bg-state-preempting' : 'bg-link'
	);
	const maxCost = $derived(Math.max(...budget.projects.map((p) => p.cost), 0));
	const current = $derived(budget.month === thisMonth);
	const set = $derived(budget.budget != null && budget.remaining != null);
	let open = $state(false);

	const monthHref = (month: string) =>
		withParam(page.url, 'month', month === thisMonth ? null : month);
</script>

<!-- The month's budget as one line in the header; the breakdown opens beside it on request.
     The line turns amber from 80% used and red when over, so a warning needs no click. -->
<Popover.Root bind:open>
	<Popover.Trigger
		variant={open ? 'quiet-on' : 'quiet'}
		size="bar"
		class={['tabular-nums', className, over ? 'text-destructive' : near && 'text-state-preempting']}
		{@attach hint(t('home.budgetMonth', { month: monthName(budget.month) }))}
	>
		{#if set}
			{t(over ? 'home.over' : 'home.left', { amount: fmt(Math.abs(budget.remaining!)) })}
		{:else}
			{t('home.spent', { amount: fmt(budget.spent) })}
		{/if}
		{#if !current}<span class="text-muted-foreground">· {monthName(budget.month)}</span>{/if}
		<Icon name="chevron-down" size="sm" class={open ? 'rotate-180' : undefined} />
	</Popover.Trigger>
	<Popover.Content
		align="end"
		collisionPadding={16}
		class="grid w-[min(20rem,calc(100vw-2rem))] grid-cols-1 gap-5 p-4 text-body"
		aria-labelledby="budget-title"
	>
		<div class="-mt-1 -mr-1 flex h-7 items-center gap-1">
			<!-- The whole workspace's, whatever the feed shows. -->
			<h2 id="budget-title" class="min-w-0 flex-1 truncate font-medium text-muted-foreground">
				{t('home.budgetOf', { org: page.data.shell?.orgName ?? budget.org })}
			</h2>
			<Button
				variant="quiet"
				size="icon-bar"
				href={monthHref(shiftMonth(budget.month, -1))}
				data-sveltekit-noscroll
				aria-label={t('home.previousMonth')}
				icon="chevron-left"
			/>
			<span class="w-26 text-center text-muted-foreground tabular-nums"
				>{monthName(budget.month)}</span
			>
			<Button
				variant="quiet"
				size="icon-bar"
				class={current ? 'pointer-events-none opacity-40' : undefined}
				href={current ? undefined : monthHref(shiftMonth(budget.month, 1))}
				data-sveltekit-noscroll
				aria-label={t('home.nextMonth')}
				aria-disabled={current}
				icon="chevron-right"
			/>
		</div>

		<div class="grid gap-2">
			{#if set}
				<p class="flex flex-wrap items-baseline gap-x-2 gap-y-1">
					<Message
						text={t(over ? 'home.overOf' : 'home.leftOf', {
							amount: fmt(Math.abs(budget.remaining!)),
							total: fmt(budget.budget!)
						})}
					>
						{#snippet amount(inner)}
							<span class={['text-title leading-none tabular-nums', over && 'text-destructive']}
								>{inner}</span
							>
						{/snippet}
						{#snippet rest(inner)}
							<span class="whitespace-nowrap text-muted-foreground">{inner}</span>
						{/snippet}
					</Message>
				</p>
				<div
					class="h-1 overflow-hidden rounded-full bg-muted"
					role="meter"
					aria-label={t('home.budgetUsed')}
					aria-valuemin={0}
					aria-valuemax={100}
					aria-valuenow={Math.round(used * 100)}
				>
					<div
						class={['h-full rounded-full', tone]}
						style:width="{Math.min(100, used * 100)}%"
					></div>
				</div>
				<p class="text-muted-foreground tabular-nums">
					{t('home.spentHours', { amount: fmt(budget.spent), hours: hours(budget.gpu_hours) })}
				</p>
			{:else}
				<p class="flex flex-wrap items-baseline gap-x-2 gap-y-1">
					<Message text={t('home.spentAmount', { amount: fmt(budget.spent) })}>
						{#snippet amount(inner)}
							<span class="text-title leading-none tabular-nums">{inner}</span>
						{/snippet}
						{#snippet rest(inner)}<span class="text-muted-foreground">{inner}</span>{/snippet}
					</Message>
				</p>
				<p class="text-muted-foreground tabular-nums">
					<Message
						text={t(admin ? 'home.noBudgetSet' : 'home.noBudget', {
							hours: hours(budget.gpu_hours)
						})}
					>
						{#snippet link(inner)}<a
								class="text-link hover:underline"
								href={orgHref(budget.org, 'budget')}>{inner}</a
							>{/snippet}
					</Message>
				</p>
			{/if}
			{#if budget.excluded.projects}
				<p class="text-muted-foreground">
					{t('home.leavesOut', {
						amount: fmt(budget.excluded.cost),
						n: budget.excluded.projects
					})}
					{#if admin}<a
							class="text-link hover:underline"
							href={orgHref(budget.org, 'budget', 'deleted-projects')}>{t('home.manage')}</a
						>{/if}
				</p>
			{/if}
		</div>

		<div>
			<ul aria-label={t('home.byProject')}>
				{#each budget.projects.slice(0, TOP_PROJECTS) as p (p.project)}
					<li
						class="py-1.5"
						{@attach hint(t('home.projectUse', { hours: hours(p.gpu_hours), runs: p.runs }))}
					>
						<div class="flex items-baseline gap-2">
							{#if p.project}
								<a
									class="min-w-0 flex-1 truncate hover:text-link"
									href={projectHref(budget.org, p.project)}
								>
									{p.project}
								</a>
							{:else if admin}
								<a
									class="min-w-0 flex-1 truncate text-muted-foreground hover:text-link"
									href={orgHref(budget.org, 'budget', 'deleted-projects')}
								>
									{t('home.deletedProjects')}
								</a>
							{:else}
								<span class="min-w-0 flex-1 truncate text-muted-foreground"
									>{t('home.deletedProjects')}</span
								>
							{/if}
							<span class="text-muted-foreground tabular-nums">{fmt(p.cost)}</span>
						</div>
						<div class="mt-1 h-0.5 rounded-full bg-muted">
							<div
								class="h-full rounded-full bg-link/60"
								style:width="{maxCost ? (p.cost / maxCost) * 100 : 0}%"
							></div>
						</div>
					</li>
				{:else}
					<li class="py-1.5 text-muted-foreground">
						{t('home.noGpuTime', { month: monthName(budget.month) })}
					</li>
				{/each}
			</ul>
			{#if budget.projects.length > TOP_PROJECTS}
				<p class="mt-1 text-small text-faint">
					{t('home.moreProjects', { n: budget.projects.length - TOP_PROJECTS })}
				</p>
			{/if}
		</div>

		{#if budget.top_runs.length}
			<div>
				<ol aria-label={t('home.topRuns')}>
					{#each budget.top_runs.slice(0, TOP_RUNS) as run (`${run.project}/${run.id}`)}
						{@const hardware = gpus(run.gpu_type, run.gpu_count)}
						<li class="flex items-baseline gap-2 py-1.5">
							<a
								class="min-w-0 flex-1 truncate hover:text-link"
								href={runHref(run.entity, run.project, run.id)}
								{@attach hint(
									t('home.runUse', {
										project: run.project,
										owner: run.owner?.name,
										gpus: hardware,
										hours: hours(run.gpu_hours)
									})
								)}
							>
								{run.display_name ?? run.id}
							</a>
							<span class="text-muted-foreground tabular-nums">{fmt(run.cost)}</span>
						</li>
					{/each}
				</ol>
			</div>
		{/if}
	</Popover.Content>
</Popover.Root>
