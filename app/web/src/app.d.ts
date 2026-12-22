// See https://svelte.dev/docs/kit/types#app.d.ts
// for information about these interfaces
import type { SessionUser } from '#lib/server/session.ts';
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
			/** The page needs S3 storage, and this server has none: an empty state, not an error. */
			noS3?: boolean;
		}
		interface Locals {
			/** What requests to Flock authenticate with: the session's access token. */
			token: string | null;
			/** The signed-in user; null when nobody is signed in. */
			user: SessionUser | null;
			/** The appearance from the theme cookie. */
			theme: Theme;
		}
		// interface PageData {}
		// interface PageState {}
		// interface Platform {}
	}
}

export {};
