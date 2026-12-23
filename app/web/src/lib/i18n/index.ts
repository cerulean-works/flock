import { setWords, type Words } from '@cerulean-works/ui';
import type { Messages } from './en/index.ts';
import { LOCALE_COOKIE, type Locale } from './locale.ts';

/** A language: the app's messages and the shared library's own words. */
export interface Table {
	locale: Locale;
	messages: Messages;
	words: Words;
}

export type MessageKey = keyof Messages;
/** What a message takes: nothing for a plain one, its named values for the others. */
export type MessageArgs<K extends MessageKey> = Messages[K] extends (args: infer A) => string
	? [A]
	: [];

let table: () => Table;

/**
 * Where the messages come from. The server answers each request in its own language
 * (hooks.server.ts); a browser loads one language as the app starts (hooks.client.ts).
 */
export function useMessages(source: () => Table) {
	table = source;
	setWords(() => source().words);
}

/** The language in use. */
export const locale = () => table().locale;

/**
 * A message in the language in use. Call it where the text is drawn, never as a module loads: the
 * server's modules load once, for readers of every language.
 */
export function t<K extends MessageKey>(key: K, ...args: MessageArgs<K>): string {
	const message = table().messages[key] as string | ((args?: unknown) => string);
	return typeof message === 'string' ? message : message(args[0]);
}

/** Keeps a language and opens the page again in it. */
export function setLocale(to: Locale) {
	document.cookie = `${LOCALE_COOKIE}=${to}; path=/; max-age=${60 * 60 * 24 * 365}; samesite=lax`;
	location.reload();
}
