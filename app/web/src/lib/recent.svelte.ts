import { RecentVisits, type IconName } from '@cerulean-works/ui';

/**
 * Pages opened lately (runs, projects, groups, datasets, models, buckets), newest first, kept
 * in this browser per user: the command field lists them first (Harry: recent ranked higher).
 */
export const recent = new RecentVisits({ key: 'flock:recent' });

/** The icon of a route's page, if it's one worth going back to. */
export function visitIcon(route: string | null): IconName | null {
	if (!route) return null;
	if (route.includes('/runs/[run]')) return 'activity';
	if (route.includes('/groups/[group]')) return 'layers';
	if (route === '/(app)/[entity]/[project]') return 'folder';
	if (route.startsWith('/(app)/datasets/')) return 'database';
	if (route.startsWith('/(app)/models/')) return 'box';
	if (route.startsWith('/(app)/storage/')) return 'hard-drive';
	return null;
}
