import type { ClientInit } from '@sveltejs/kit/hooks';
import { WORDS } from '@cerulean-works/ui';
import { useMessages, type Table } from '#lib/i18n/index.ts';

const english = async (): Promise<Table> => {
	const { default: messages } = await import('#lib/i18n/en/index.ts');
	return { locale: 'en', messages, words: WORDS };
};

const chinese = async (): Promise<Table> => {
	const [{ default: messages }, { default: words }] = await Promise.all([
		import('#lib/i18n/zh-TW/index.ts'),
		import('#lib/i18n/zh-TW/ui.ts')
	]);
	return { locale: 'zh-TW', messages, words };
};

/** Loads the page's language, and only that one, before anything is drawn from it. */
export const init: ClientInit = async () => {
	const table = await (document.documentElement.lang === 'zh-TW' ? chinese() : english());
	useMessages(() => table);
};
