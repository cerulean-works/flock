import { projectUrl } from './cache.ts';
import { RUN_POINTS } from './run.ts';

export const openingCurveQuery = `max_points=${RUN_POINTS}&finished_only=true`;
export const openingCurveUrl = (entity: string, project: string, run: string) =>
	`${projectUrl(entity, project)}/runs/${encodeURIComponent(run)}/curves?${openingCurveQuery}`;

/** One click can start its curves alongside SvelteKit's server data. A hover may already
 * have started the page load. Keep only its URL as a hint, never a cached run response. */
let lastLoad: string | undefined;
let pending: { url: string; response: Promise<Response>; controller: AbortController } | undefined;

export function preloadRunCurves(url: string, navigation: Promise<void>) {
	if (lastLoad === url) {
		lastLoad = undefined;
		return;
	}
	pending?.controller.abort();
	const controller = new AbortController();
	const response = fetch(url, { signal: controller.signal });
	void response.catch(() => {}); // The route handles failure if it consumes this fetch.
	const request = { url, response, controller };
	pending = request;
	const release = () => {
		if (pending === request) {
			pending = undefined;
			controller.abort();
		}
	};
	void navigation.then(release, release);
}

export function takeRunCurves(url: string, fetcher: typeof fetch) {
	if (pending?.url !== url) {
		lastLoad = url;
		return fetcher(url);
	}
	const { response } = pending;
	pending = undefined;
	return response;
}
