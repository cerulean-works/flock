import type { ClientInit } from '@sveltejs/kit/hooks';
import { setWords } from '@cerulean-works/ui';
import { useMessages } from '#lib/i18n/index.ts';

/** Loads the page's language, and only that one, before anything is drawn from it. */
export const init: ClientInit = async () => {
	if (document.documentElement.lang === 'zh-TW') {
		const [{ default: messages }, { default: words }] = await Promise.all([
			import('#lib/i18n/zh-TW/index.ts'),
			import('#lib/i18n/zh-TW/ui.ts')
		]);
		useMessages(() => ({ locale: 'zh-TW', messages }));
		setWords(() => words);
	} else {
		const { default: messages } = await import('#lib/i18n/en/index.ts');
		useMessages(() => ({ locale: 'en', messages }));
	}
};
