/** The languages the interface is in. Each has a message file beside this one. */
export const LOCALES = ['en', 'zh-TW'] as const;
export type Locale = (typeof LOCALES)[number];

/** Each language by its own name, as the picker lists it. */
export const LOCALE_NAMES: Record<Locale, string> = { en: 'English', 'zh-TW': '繁體中文' };

/** The cookie keeping the language picked in the app, read by the server's hook. */
export const LOCALE_COOKIE = 'flock-locale';

/** The language of a browser's tag: Chinese only where it says Traditional or a place that writes it. */
function localeOf(tag: string): Locale | null {
	// A header may name anything, and `Intl.Locale` throws on what isn't a language.
	if (!/^[a-z]{2,3}(-[a-z]{4})?(-([a-z]{2}|\d{3}))?$/i.test(tag)) return null;
	const { language, script, region } = new Intl.Locale(tag).maximize();
	if (language === 'en') return 'en';
	return language === 'zh' && (script === 'Hant' || region === 'TW') ? 'zh-TW' : null;
}

/** The language of a request: the one picked, else the browser's first that the app has, else English. */
export function pickLocale(cookie: string | undefined, acceptLanguage: string | null): Locale {
	const picked = LOCALES.find((l) => l === cookie);
	if (picked) return picked;
	const wanted = (acceptLanguage ?? '')
		.split(',')
		.map((part) => {
			const [tag, q] = part.trim().split(/\s*;\s*q=/);
			return { tag, q: q === undefined ? 1 : Number(q) };
		})
		.filter(({ tag, q }) => q > 0)
		.sort((a, b) => b.q - a.q);
	for (const { tag } of wanted) {
		const locale = localeOf(tag);
		if (locale) return locale;
	}
	return 'en';
}
