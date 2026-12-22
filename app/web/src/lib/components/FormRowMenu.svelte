<script lang="ts">
	import { DropdownMenu, type IconName } from '@cerulean-works/ui';
	import { enhance, type SubmitFunction } from '$app/forms';
	import RowMenu from '#lib/components/RowMenu.svelte';

	interface Props {
		/** The row's name, for the ⋯ button's label. */
		name: string;
		/** The form action the item posts to, e.g. `?/deleteKey`. */
		action: string;
		/** Hidden fields the action reads, in order (a name may repeat). */
		fields: [string, string | number][];
		/** The item's words, e.g. `Delete key`. */
		label: string;
		icon?: IconName;
		/** The form's `enhance` callback (a `Mutation`'s). */
		submit: SubmitFunction;
	}

	let { name, action, fields, label, icon = 'trash', submit }: Props = $props();

	let form = $state<HTMLFormElement>();
</script>

<!-- A row's ⋯ menu holding one destructive action that posts a form: the removal sits behind the
     menu, apart from what the row is used for every day (Shneiderman 5). -->
<form bind:this={form} method="POST" {action} use:enhance={submit} class="contents">
	{#each fields as [key, value], i (i)}<input type="hidden" name={key} {value} />{/each}
</form>
<RowMenu {name}>
	<DropdownMenu.Item variant="destructive" {icon} onSelect={() => form?.requestSubmit()}>
		{label}
	</DropdownMenu.Item>
</RowMenu>
