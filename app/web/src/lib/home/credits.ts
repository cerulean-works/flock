/** Service lines Canopy's Burn splits spend into, as its balance card names them (each label a message's key). */
export const CREDIT_SERVICES = [
	{ key: 'HPC', label: 'home.serviceHpc' },
	{ key: 'Other', label: 'home.serviceOther' },
	{ key: 'HFS', label: 'home.serviceHfs' },
	{ key: 'VDS', label: 'home.serviceVds' },
	{ key: 'VCS', label: 'home.serviceVcs' }
] as const;

export type CreditService = (typeof CREDIT_SERVICES)[number]['key'];

/** The NCHC wallet as Canopy's Burn reads it (its `/api/burn/summary`), in credits. */
export interface Credits {
	project: { id: string; code: string; name: string };
	/** When Canopy last pulled iService (ISO), if known. */
	generated_at: string | null;
	/** Credits left, and granted over the wallet's life. */
	balance: number;
	granted: number;
	/** YYYY-MM-DD: when the grant expires. */
	valid_to: string;
	/** One month's spend (Taiwan time), in all and by service. */
	month: { month: string; spent: number; by_service: Record<CreditService, number> };
	/** At the last 7 days' pace: credits a day, and the day they run out. */
	runway: { per_day: number; out: string | null };
	/** Canopy's Burn page on this workspace, as people open it. */
	url: string;
}

/** "9,620,967": credits are whole for reading. */
export const credits = (n: number) => Math.round(n).toLocaleString('en-US');
