import type { BreadcrumbItem } from '@cerulean-works/ui';
import { page } from '$app/state';
import type { Crumb } from '#lib/storage.ts';
import { entityHref, projectHref } from '#lib/workspace/url.ts';

export interface TrailOptions {
	/** The steps between the org (and project) and the title, such as Groups. */
	steps?: readonly Crumb[];
	/**
	 * Lead the trail with the org. Off on Datasets, Models and Storage, whose trail starts at
	 * the tab (the sidebar's foot already names the org).
	 */
	org?: boolean;
	/**
	 * The project leading the trail, in place of the address's (null for none: a 404's project
	 * that doesn't exist).
	 */
	project?: string | null;
}

/**
 * The breadcrumbs before a page's title, Linear-style: org / project / steps, each a link. The
 * org and the project come from the address (`entity` on the workspace pages, `org` on the
 * others), and neither repeats a title that already names it. Reads the route's state, so call
 * it where the result is tracked (a template, a `$derived`).
 */
export function trailTo(
	title: string,
	{ steps = [], org: withOrg = true, project: projectOverride }: TrailOptions = {}
): BreadcrumbItem[] {
	const org = page.params.entity ?? page.params.org ?? null;
	const orgName = page.data.shell?.orgName ?? org;
	const project = projectOverride === undefined ? (page.params.project ?? null) : projectOverride;
	return [
		...(withOrg && org && orgName && title !== orgName
			? [{ label: orgName, href: entityHref(org) }]
			: []),
		...(org && project && title !== project
			? [{ label: project, href: projectHref(org, project) }]
			: []),
		...steps
	];
}
