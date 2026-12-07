<script lang="ts">
	import { Slider as SliderPrimitive } from 'bits-ui';
	import { cn, type WithoutChildrenOrChild } from '@cerulean-works/ui';

	let {
		ref = $bindable(null),
		value = $bindable(),
		orientation = 'horizontal',
		class: className,
		...restProps
	}: WithoutChildrenOrChild<SliderPrimitive.RootProps> = $props();
</script>

<!--
	A range slider (smoothing, panel settings). @cerulean-works/ui has none yet, so this one
	stays here, on the library's tokens. The cast: a discriminated union and the destructuring a
	bindable needs don't get along.
-->
<SliderPrimitive.Root
	bind:ref
	bind:value={value as never}
	{orientation}
	class={cn(
		'relative flex w-full touch-none items-center select-none data-disabled:opacity-50',
		'data-[orientation=vertical]:h-full data-[orientation=vertical]:min-h-40',
		'data-[orientation=vertical]:w-auto data-[orientation=vertical]:flex-col',
		className
	)}
	{...restProps}
>
	{#snippet children({ thumbItems })}
		<span
			class={[
				'relative grow overflow-hidden rounded-full bg-muted',
				orientation === 'horizontal' ? 'h-1 w-full' : 'h-full w-1'
			]}
		>
			<SliderPrimitive.Range
				class={['absolute bg-primary', orientation === 'horizontal' ? 'h-full' : 'w-full']}
			/>
		</span>
		{#each thumbItems as thumb (thumb.index)}
			<SliderPrimitive.Thumb
				index={thumb.index}
				class="relative block size-3 shrink-0 rounded-full border border-ring bg-background select-none after:absolute after:-inset-2 disabled:pointer-events-none disabled:opacity-50"
			/>
		{/each}
	{/snippet}
</SliderPrimitive.Root>
