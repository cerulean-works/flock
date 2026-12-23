/** S3 keys, lifetimes and buckets, as the account and organization pages show them. */

import { t } from './i18n/index.ts';
import type { S3Key } from './types.ts';

const HOUR = 3600;
const DAY = 86_400;

/** A lifetime choice: seconds, or null for never. */
export interface Lifetime {
	label: string;
	seconds: number | null;
}

/** Expiries a long-lived key can have (D60). */
export const KEY_EXPIRIES: Lifetime['seconds'][] = [
	8 * HOUR,
	DAY,
	7 * DAY,
	30 * DAY,
	90 * DAY,
	365 * DAY,
	null
];

/** What an org's maximum key lifetime can be set to (D56). */
export const MAX_LIFETIMES = KEY_EXPIRIES.filter((seconds) => seconds !== 8 * HOUR);

/** What an org's ephemeral key lifetime can be set to, before the maximum caps it. */
export const EPHEMERAL_LIFETIMES = [HOUR, 4 * HOUR, 8 * HOUR, 12 * HOUR, DAY, 7 * DAY, 30 * DAY];

/** `seconds` in words: "8 hours", "30 days", "never" (null). */
export function lifetimeLabel(seconds: number | null): string {
	if (seconds === null) return t('s3.never');
	if (seconds % DAY === 0) return t('s3.days', { n: seconds / DAY });
	if (seconds % HOUR === 0) return t('s3.hours', { n: seconds / HOUR });
	return t('s3.minutes', { n: Math.round(seconds / 60) });
}

/** Whether a lifetime of `seconds` (null: never) fits under `max` (null: no limit). */
export const fits = (seconds: number | null, max: number | null) =>
	max === null || (seconds !== null && seconds <= max);

/** The expiries a new key for an org with maximum `max` can have, with why others can't. */
export function expiryChoices(max: number | null): (Lifetime & { disabled: string | null })[] {
	return KEY_EXPIRIES.map((seconds) => ({
		label: seconds === null ? t('s3.neverChoice') : lifetimeLabel(seconds),
		seconds,
		disabled: fits(seconds, max) ? null : t('s3.overMaximum', { max: lifetimeLabel(max) })
	}));
}

/** The ephemeral lifetimes an org with maximum `max` can choose, keeping `current` listed. */
export function ephemeralChoices(max: number | null, current: number): Lifetime[] {
	const choices = EPHEMERAL_LIFETIMES.filter((seconds) => fits(seconds, max));
	if (!choices.includes(current)) choices.push(current);
	return choices
		.sort((a, b) => a - b)
		.map((seconds) => ({ label: lifetimeLabel(seconds), seconds }));
}

/** A machine's (or API key's) ephemeral keys, shown as one line. */
export interface EphemeralGroup {
	/** `session:<id>` or `api-key:<id>`. */
	id: string;
	source: string;
	kind: 'machine' | 'api key';
	keys: S3Key[];
}

/** The keys made in the UI, and the ephemeral ones folded per issuing machine or API key. */
export function groupKeys(keys: S3Key[]): { longLived: S3Key[]; ephemeral: EphemeralGroup[] } {
	const longLived: S3Key[] = [];
	const groups = new Map<string, EphemeralGroup>();
	for (const key of keys) {
		if (!key.ephemeral) {
			longLived.push(key);
			continue;
		}
		const machine = key.session_id !== null;
		const id = machine ? `session:${key.session_id}` : `api-key:${key.api_key_id}`;
		let group = groups.get(id);
		if (!group) {
			group = {
				id,
				source: key.source ?? (machine ? t('s3.fromBrowser') : t('s3.fromApiKey')),
				kind: machine ? 'machine' : 'api key',
				keys: []
			};
			groups.set(id, group);
		}
		group.keys.push(key);
	}
	return { longLived, ephemeral: [...groups.values()] };
}

/** Ready-to-paste ways to use a key. */
export function keySnippets(
	key: { access_key_id: string; secret_access_key: string; endpoint: string; region: string },
	profile = 'flock'
): { label: string; code: string }[] {
	const { access_key_id: id, secret_access_key: secret, endpoint, region } = key;
	return [
		{
			label: t('s3.cliProfile'),
			code: [
				`[profile ${profile}]`,
				`aws_access_key_id = ${id}`,
				`aws_secret_access_key = ${secret}`,
				`endpoint_url = ${endpoint}`,
				`region = ${region}`,
				's3 =',
				'    addressing_style = path'
			].join('\n')
		},
		{
			label: 'boto3',
			code: [
				'import boto3',
				'from botocore.config import Config',
				'',
				's3 = boto3.client(',
				'    "s3",',
				`    endpoint_url="${endpoint}",`,
				`    region_name="${region}",`,
				`    aws_access_key_id="${id}",`,
				`    aws_secret_access_key="${secret}",`,
				'    config=Config(s3={"addressing_style": "path"}),',
				')'
			].join('\n')
		},
		{
			label: t('s3.environment'),
			code: [
				`export AWS_ACCESS_KEY_ID=${id}`,
				`export AWS_SECRET_ACCESS_KEY=${secret}`,
				`export AWS_ENDPOINT_URL=${endpoint}`,
				`export AWS_REGION=${region}`
			].join('\n')
		}
	];
}

/**
 * Why `name` can't be a bucket name, or null: S3's rules, within `limit` characters (what is
 * left of S3's 63 after the organization's prefix).
 */
export function bucketNameError(name: string, limit: number): string | null {
	if (!name) return t('models.enterName');
	if (name.length > limit) return t('models.nameTooLong', { limit });
	if (!/^[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?$/.test(name)) return t('s3.bucketLetters');
	if (name.includes('..')) return t('s3.bucketDots');
	return null;
}

/** How a bucket event was asked for, in words. */
export function eventVia(detail: {
	via?: string;
	machine?: string;
	key_name?: string;
	objects?: number;
}): string {
	switch (detail.via) {
		case 'ui':
			return t('s3.viaUi');
		case 'cli':
			return t('s3.viaCli', { machine: detail.machine });
		case 'api':
			return t('s3.viaApi', { key: detail.key_name });
		case 'org':
			return t('s3.viaOrg');
		case 'flock':
			return t('s3.viaFlock');
		case 'purge':
			return t('s3.viaPurge', { objects: detail.objects });
		default:
			return '';
	}
}
