// See https://svelte.dev/docs/kit/types#app.d.ts
// for information about these interfaces
import type { SessionUser } from '#lib/server/session.ts';
import type { Locale } from '#lib/i18n/locale.ts';
import type { Theme } from '@cerulean-works/ui';

declare module 'svelte/elements' {
	interface AriaAttributes {
		'aria-description'?: string | null;
	}
}

declare global {
	namespace App {
		interface Error {
			message: string;
		}
		interface Locals {
			/** What requests to Flock authenticate with: the session's access token. */
			token: string | null;
			/** The signed-in user; null when nobody is signed in. */
			user: SessionUser | null;
			/** The appearance from the theme cookie. */
			theme: Theme;
			/** The interface's language: the one picked, else the browser's. */
			locale: Locale;
		}
		// interface PageData {}
		// interface PageState {}
		// interface Platform {}
	}
}

export {};
