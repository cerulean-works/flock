import { resolve } from '$app/paths';
import type { ResolvedPathname } from '$app/types';
import { t } from './i18n/index.ts';

/**
 * Settings (S10, G1, G2): the account's, an organization's and the server's (super admins), each
 * one page of sections, listed in the sidebar as its table of contents while one is open.
 */

export interface SettingsSection {
	slug: string;
	label: string;
}

export type OrgSection =
	'general' | 'members' | 'budget' | 'storage' | 'assistant' | 'deleted' | 'import';
export type AccountSection =
	'profile' | 'organizations' | 'keys' | 'sign-ins' | 'appearance' | 'language';
export type AdminSection = 'organizations' | 'accounts';

/** What decides which of an org's sections the viewer sees. */
export interface OrgAccess {
	/** An admin of it, or a super admin. */
	admin: boolean;
	/** Import from W&B: super admins, or anyone while an import is running or just ran. */
	importing: boolean;
	/** The NCHC credit dashboard stands in for the budget: only GPU rates, in credits, are left. */
	credits?: boolean;
}

export function orgSections({ admin, importing, credits = false }: OrgAccess): SettingsSection[] {
	return [
		admin && { slug: 'general', label: t('settings.general') },
		{ slug: 'members', label: t('settings.members') },
		{ slug: 'budget', label: credits ? t('settings.gpuRates') : t('settings.budget') },
		admin && { slug: 'storage', label: t('common.storage') },
		admin && { slug: 'assistant', label: t('settings.assistant') },
		admin && { slug: 'deleted', label: t('settings.deletedData') },
		importing && { slug: 'import', label: t('settings.importFromWandb') }
	].filter((s): s is SettingsSection => !!s);
}

export const accountSections = (): SettingsSection[] => [
	{ slug: 'profile', label: t('settings.profile') },
	{ slug: 'organizations', label: t('common.organizations') },
	{ slug: 'keys', label: t('settings.keys') },
	{ slug: 'sign-ins', label: t('settings.signIns') },
	{ slug: 'appearance', label: t('settings.appearance') },
	{ slug: 'language', label: t('settings.language') }
];

export const adminSections = (): SettingsSection[] => [
	{ slug: 'organizations', label: t('common.organizations') },
	{ slug: 'accounts', label: t('settings.accounts') }
];

/**
 * Old anchors that aren't a section's own id: they land on the section holding them. (Parts of a
 * section keep their old ids, `#budget-warnings` or `#deleted-models`, and land on themselves.)
 */
const ACCOUNT_ALIASES: Record<string, AccountSection> = { 's3-keys': 'keys' };

/** The element an `#anchor` on a settings page stands for. */
export const settingsTarget = (hash: string, area: 'org' | 'account' | 'admin') => {
	const id = decodeURIComponent(hash.replace(/^#/, ''));
	return (area === 'account' && ACCOUNT_ALIASES[id]) || id;
};

const query = (search?: Record<string, string>) =>
	search && Object.keys(search).length ? `?${new URLSearchParams(search)}` : '';

/**
 * An org's settings, at a section, or a part of one (`anchor`) to scroll to: one page per area,
 * the sidebar its table of contents.
 */
export const orgSettingsHref = (org: string, section: OrgSection, anchor?: string) =>
	`${resolve('/(app)/orgs/[org]', { org })}#${anchor ?? section}` as ResolvedPathname;
export const accountHref = (section: AccountSection, search?: Record<string, string>) =>
	`${resolve('/(app)/account')}${query(search)}#${section}` as ResolvedPathname;
export const adminHref = (section: AdminSection) =>
	`${resolve('/(app)/admin')}#${section}` as ResolvedPathname;

/** A part of a section (Invite people, Budget warnings): quieter, under its section's heading. */
export const SETTINGS_SUBHEADING = 'text-body font-medium text-subtle';
