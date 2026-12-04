/** Authorized workspace snapshots and sampled curves share one per-origin byte budget. */
const LIMIT = 128 * 1024 * 1024;
interface Entry {
	key: string;
	version: string;
	size: number;
	used: number;
}

let opening: Promise<IDBDatabase> | undefined;
function database() {
	return (opening ??= new Promise<IDBDatabase>((resolve, reject) => {
		const open = indexedDB.open('flock-workspace-v1', 1);
		open.onupgradeneeded = () => {
			open.result.createObjectStore('entries', { keyPath: 'key' });
			open.result.createObjectStore('bytes');
		};
		open.onsuccess = () => {
			open.result.onversionchange = () => {
				open.result.close();
				opening = undefined;
			};
			resolve(open.result);
		};
		open.onerror = () => {
			opening = undefined;
			reject(open.error);
		};
	}));
}

function request<T>(req: IDBRequest<T>): Promise<T> {
	return new Promise((resolve, reject) => {
		req.onsuccess = () => resolve(req.result);
		req.onerror = () => reject(req.error);
	});
}

/** Read the validator without copying a potentially large curve blob. */
export async function savedVersion(key: string): Promise<string | undefined> {
	try {
		const db = await database();
		const entry: Entry | undefined = await request(
			db.transaction('entries').objectStore('entries').get(key)
		);
		return entry?.version;
	} catch {
		return undefined;
	}
}

export async function savedBytes(key: string, version: string): Promise<ArrayBuffer | undefined> {
	try {
		const db = await database();
		const tx = db.transaction(['entries', 'bytes'], 'readwrite');
		const entries = tx.objectStore('entries');
		const entry: Entry | undefined = await request(entries.get(key));
		if (entry?.version !== version) return;
		entries.put({ ...entry, used: Date.now() });
		return await request(tx.objectStore('bytes').get(key));
	} catch {
		return undefined;
	}
}

let generation = 0;
export const storageGeneration = () => generation;

export async function saveBytes(key: string, version: string, bytes: ArrayBuffer, started: number) {
	if (bytes.byteLength > LIMIT) return;
	// Live table cells are views into the decoded FLK2 buffer and may change during IDB I/O.
	const snapshot = bytes.slice(0);
	try {
		const db = await database();
		if (started !== generation) return;
		const tx = db.transaction(['entries', 'bytes'], 'readwrite');
		const entries = tx.objectStore('entries');
		const bodies = tx.objectStore('bytes');
		const others: Entry[] = (await request<Entry[]>(entries.getAll())).filter((e) => e.key !== key);
		let size = others.reduce((sum, e) => sum + e.size, bytes.byteLength);
		if (size > LIMIT) {
			for (const old of others.sort((a, b) => a.used - b.used)) {
				entries.delete(old.key);
				bodies.delete(old.key);
				size -= old.size;
				if (size <= LIMIT) break;
			}
		}
		bodies.put(snapshot, key);
		entries.put({ key, version, size: bytes.byteLength, used: Date.now() } satisfies Entry);
	} catch {
		/* Private browsing and quota failures fall back to the network. */
	}
}

export async function forgetWorkspaceBytes(prefix = '') {
	generation++;
	try {
		const db = await database();
		const tx = db.transaction(['entries', 'bytes'], 'readwrite');
		const range = prefix ? IDBKeyRange.bound(prefix, prefix + '\uffff') : undefined;
		for (const name of ['entries', 'bytes']) {
			const store = tx.objectStore(name);
			if (range) store.delete(range);
			else store.clear();
		}
	} catch {
		/* Storage may be disabled. */
	}
}
