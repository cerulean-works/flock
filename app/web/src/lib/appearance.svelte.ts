import { Appearance } from '@cerulean-works/ui';

/** The cookie keeping the appearance picked on the account page, read by the server's hook. */
export const THEME_COOKIE = 'flock-theme';

/**
 * Flock's appearance: `appearance.set(theme)` applies it at once and keeps it; `.dark` mirrors
 * <html>, for what CSS can't reach (canvas colours, the run palette).
 */
export const appearance = new Appearance({ cookie: THEME_COOKIE });
