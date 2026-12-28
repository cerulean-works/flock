<script lang="ts">
	import { Dialog } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import ConnectPanel from './ConnectPanel.svelte';

	interface Props {
		org: string;
		endpoint: string;
		region: string;
		/** A bucket to name in the examples. */
		bucket: string;
	}

	let { org, endpoint, region, bucket }: Props = $props();
</script>

<!-- The Storage page's "Connect" button, opening how to reach the buckets from any S3 client. -->
<Dialog.Root>
	<Dialog.Trigger variant="quiet" size="bar" icon="plug">
		<span class="max-sm:sr-only">{t('storage.connect')}</span>
	</Dialog.Trigger>
	<Dialog.Content class="max-h-[calc(100dvh-4rem)] overflow-y-auto sm:max-w-xl">
		<Dialog.Header>
			<Dialog.Title>{t('storage.connect')}</Dialog.Title>
			<Dialog.Description>
				{t('storage.connectBody')}
			</Dialog.Description>
		</Dialog.Header>
		<ConnectPanel {org} {endpoint} {region} {bucket} />
	</Dialog.Content>
</Dialog.Root>
