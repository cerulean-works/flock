import { expect, it } from 'vitest';
import {
	forgetWorkspaceBytes,
	saveBytes,
	savedBytes,
	savedVersion,
	storageGeneration
} from './workspace-storage.ts';

it('requires the current version and account and discards outstanding writes on revocation', async () => {
	const prefix = '123|/api/projects/test/private/';
	const key = prefix + 'runs?layout=charts';
	const bytes = new Uint8Array([1, 2, 3]).buffer;
	const started = storageGeneration();
	const writing = saveBytes(key, 'cursor-25', bytes, started);
	new Uint8Array(bytes)[0] = 9;
	await writing;
	expect(await savedVersion(key)).toBe('cursor-25');
	expect(await savedBytes(key, 'cursor-25')).toEqual(new Uint8Array([1, 2, 3]).buffer);
	expect(await savedBytes(key, 'cursor-26')).toBeUndefined();
	expect(await savedBytes(key.replace('123|', '124|'), 'cursor-25')).toBeUndefined();
	await forgetWorkspaceBytes(prefix);
	await saveBytes(key, 'cursor-25', bytes, started);
	expect(await savedVersion(key)).toBeUndefined();
});
