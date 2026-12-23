import { WORDS } from '@cerulean-works/ui';
import en from '#lib/i18n/en/index.ts';
import { useMessages } from '#lib/i18n/index.ts';

// Tests read the interface in English, as the hooks set it up in the app.
useMessages(() => ({ locale: 'en', messages: en, words: WORDS }));
