import type { ClientInit } from '@sveltejs/kit/hooks';
import { useMessages } from '#lib/i18n/index.ts';
import type { Locale } from '#lib/i18n/locale.ts';

/** Loads the page's language, and only that one, before anything is drawn from it. */
export const init: ClientInit = async () => {
	const locale = document.documentElement.lang as Locale;
	const { default: messages } =
		locale === 'zh-TW'
			? await import('#lib/i18n/zh-TW/index.ts')
			: await import('#lib/i18n/en/index.ts');
	useMessages(() => ({ locale, messages }));
};
