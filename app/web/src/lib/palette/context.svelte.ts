import { Keymap, PaletteController, getKeymap, getPalette } from '@cerulean-works/ui';
import { preloadData } from '$app/navigation';

/**
 * Where each source's rows sit at the palette's top with nothing typed, lowest first: what is
 * selected, then what this page can do, then what was opened lately, then the places.
 */
export const ORDER = {
	selected: -40,
	filter: -30,
	pick: -29,
	compare: -28,
	sort: -27,
	page: -26,
	views: -25,
	recent: -10,
	places: 0,
	projects: 1,
	groups: 2,
	runViews: 3,
	runs: 4,
	storage: 5,
	appearance: 6
} as const;

/**
 * The app's palette, for a page adding its rows. The library's `getPalette` throws where no
 * layout set one (a component mounted alone, as in its spec): there the rows go to a palette
 * nothing draws.
 */
export function pagePalette(): PaletteController {
	try {
		return getPalette();
	} catch {
		return new PaletteController();
	}
}

/** The app's keymap, or an empty one where no layout set one (see `pagePalette`). */
export function pageKeymap(): Keymap {
	try {
		return getKeymap();
	} catch {
		return new Keymap({ navigate: () => {} });
	}
}

/**
 * Reads the page of the row resting in the palette's cursor ahead, so Enter is no slower than a
 * click on a link. Only Flock's own pages: a site elsewhere (Canopy, Nest) is left alone.
 */
export function preloadPlace(href: string) {
	if (href.startsWith('/') && !href.startsWith('//')) void preloadData(href).catch(() => {});
}

/** Home's own command field: ⌘K puts the cursor there instead of opening the dialog. */
export const homeField = $state<{ focus: (() => void) | null }>({ focus: null });

/**
 * How many pages offer run views of their own (see `filterCommands`): the app's stand down
 * while one does. Counted rather than left to which source registered last, since a page's
 * effects run before the layout's on a full load and after it on a navigation.
 */
export const pageRunViews = $state({ count: 0 });
