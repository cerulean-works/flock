<script lang="ts">
	import { Segmented } from '@cerulean-works/ui';
	import { locale, setLocale, t } from '#lib/i18n/index.ts';
	import { LOCALES, LOCALE_NAMES } from '#lib/i18n/locale.ts';

	let value = $state(locale());
</script>

<Segmented
	bind:value
	options={LOCALES.map((l) => ({ value: l, label: LOCALE_NAMES[l] }))}
	label={t('settings.language')}
	onchange={setLocale}
/>
