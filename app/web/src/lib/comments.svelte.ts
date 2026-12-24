import { getContext, setContext } from 'svelte';
import { SvelteSet } from 'svelte/reactivity';
import { t } from '#lib/i18n/index.ts';
import {
	commentsUrl,
	samePoint,
	type CommentAnchor,
	type CommentPoint,
	type CommentThread,
	type PageComments
} from './comments.ts';

const NONE: PageComments = { threads: [], can_write: false, issue_repo: null };

/** The comments of the page in view: its threads, the one open, and the one being written. */
export class Comments {
	data = $state.raw<PageComments>(NONE);
	/** Whether the reader has comments open; kept on pages that have none. */
	shown = $state(false);
	/** The thread open: its id, or `draft` for the one being written. */
	open = $state<number | 'draft' | null>(null);
	draft = $state.raw<CommentAnchor | null>(null);
	/** What is typed in the open thread: kept here, since it moves from the list to its pin. */
	typed = $state('');
	/** Threads with a pin on screen; the others open in the list. */
	readonly pinned = new SvelteSet<number>();
	/** The latest read: an earlier one that answers late is dropped. */
	#read = 0;
	readonly #page: () => { entity: string; project: string; key: string | null };

	constructor(page: () => { entity: string; project: string; key: string | null }) {
		this.#page = page;
	}

	get page() {
		return this.#page().key;
	}

	/** The list is open, and a click on a plot, a row or a panel starts a thread there. */
	get active() {
		return this.shown && this.page != null;
	}

	get openThreads() {
		return this.data.threads.filter((th) => !th.resolved);
	}

	/** The open threads on an element. */
	on(element: string): CommentThread[] {
		return this.data.threads.filter(
			(th) =>
				th.anchor.element === element &&
				// A deleted run's or page's threads are listed here, but aren't about what is drawn.
				th.anchor.page === this.page &&
				!th.detached &&
				(!th.resolved || th.id === this.open)
		);
	}

	/** The open threads on exactly this place. */
	at(element: string, point: CommentPoint | null) {
		return this.on(element).filter((th) => samePoint(th.anchor.point, point));
	}

	draftAt(element: string, point: CommentPoint | null) {
		return this.draft?.element === element && samePoint(this.draft.point, point);
	}

	/** The thread open, unless it is the one being written. */
	get thread() {
		return this.data.threads.find((th) => th.id === this.open);
	}

	/** Whether a thread is open over the page, rather than in the list. */
	get floating() {
		return this.open === 'draft' || (this.open != null && this.pinned.has(this.open));
	}

	show(id: number | 'draft') {
		if (id !== this.open) this.typed = '';
		if (id !== 'draft') this.draft = null;
		this.open = id;
	}

	compose(element: string, point: CommentPoint | null) {
		if (!this.page) return;
		this.draft = { page: this.page, element, point };
		this.show('draft');
	}

	close() {
		this.open = null;
		this.draft = null;
		this.typed = '';
	}

	/** Another page is in view: nothing of the last one stays. */
	leave() {
		this.#read++;
		this.data = NONE;
		this.close();
	}

	toggle() {
		this.shown = !this.shown;
		this.close();
	}

	async load() {
		const { entity, project, key } = this.#page();
		if (!key) return;
		const read = ++this.#read;
		const url = `${commentsUrl(entity, project)}?page=${encodeURIComponent(key)}`;
		const res = await fetch(url).catch(() => null);
		const data = res?.ok ? ((await res.json()) as PageComments) : null;
		if (!data || read !== this.#read) return;
		this.data = data;
		if (typeof this.open === 'number' && !this.thread) this.close();
	}

	/** Sends a change, then reads the page's threads again. Gives why it was refused, or null. */
	async #send(method: string, op: string, body?: unknown): Promise<string | null> {
		const { entity, project } = this.#page();
		const res = await fetch(commentsUrl(entity, project, op), {
			method,
			headers: body ? { 'content-type': 'application/json' } : {},
			body: body ? JSON.stringify(body) : undefined
		}).catch(() => null);
		if (!res?.ok) {
			const said = (await res?.json().catch(() => null)) as { message?: string } | null;
			return said?.message ?? t('common.somethingWrong');
		}
		await this.load();
		return null;
	}

	async create(body: string) {
		const anchor = this.draft;
		const refused = await this.#send('POST', '', { anchor, body });
		if (!refused && this.draft === anchor) this.close();
		return refused;
	}
	reply(thread: number, body: string) {
		return this.#send('POST', String(thread), { body });
	}
	async resolve(thread: number, resolved: boolean) {
		const refused = await this.#send('PATCH', String(thread), { resolved });
		// In the list it goes to the other tab; a pin stays while its thread is open.
		if (!refused && this.open === thread && !this.pinned.has(thread)) this.close();
		return refused;
	}
	remove(thread: number, comment: number) {
		return this.#send('DELETE', `${thread}/${comment}`);
	}
}

const KEY = Symbol('comments');
export const setComments = (comments: Comments) => setContext(KEY, comments);
/** The page's comments, or undefined on a page that has none. */
export const getComments = () => getContext<Comments | undefined>(KEY);
