import { t, type MessageKey } from '#lib/i18n/index.ts';

/** Home's welcome line: picked from what's going on, the same line all day for a slot of it. */

export interface GreetingContext {
	now: Date;
	/** First name, or null; lines drop `{name}` (and its comma) when there's none. */
	name: string | null;
	/** The viewer's live runs. */
	live: { name: string; runtime: number }[];
	/** The viewer's runs that finished since the last visit. */
	landed?: number;
	/** The last visit in this browser (ms), or null the first time. */
	lastVisit: number | null;
	/** Whether an easter egg already showed today, so one comes at most once a day. */
	eggToday: boolean;
	/** 0..1, for the rare lines. */
	roll: number;
}

export interface Greeting {
	text: string;
	egg: boolean;
}

const DAY = 86_400_000;

/** Fixed dates, `M-D`. */
const DATES: Record<string, MessageKey> = {
	'1-1': 'home.greetNewYear',
	'1-5': 'home.greetBirdDay',
	'2-2': 'home.greetGroundhogDay',
	'2-15': 'home.greetHippoDay',
	'3-14': 'home.greetPiDay',
	'4-25': 'home.greetPenguinDay',
	'8-8': 'home.greetCatDay',
	'9-19': 'home.greetPirateDay',
	'10-1': 'home.greetCoffeeDay',
	'10-31': 'home.greetHalloween',
	'12-24': 'home.greetChristmasEve',
	'12-25': 'home.greetChristmas',
	'12-31': 'home.greetYearEnd'
};

/** Lunar dates, as `YYYY-M-D`: they move each year (2026 to 2030). */
const LUNAR: Record<string, MessageKey> = {};
const lunar = (key: MessageKey, days: string[]) => days.forEach((d) => (LUNAR[d] = key));
lunar('home.greetLunarNewYear', ['2026-2-17', '2027-2-6', '2028-1-26', '2029-2-13', '2030-2-3']);
lunar('home.greetLantern', ['2026-3-3', '2027-2-20', '2028-2-9', '2029-2-27', '2030-2-17']);
lunar('home.greetDragonBoat', ['2026-6-19', '2027-6-9', '2028-5-28', '2029-6-16', '2030-6-5']);
lunar('home.greetMidAutumn', ['2026-9-25', '2027-9-15', '2028-10-3', '2029-9-22', '2030-9-12']);

type Slot = 'early' | 'morning' | 'afternoon' | 'evening' | 'late';

const TIME: Record<Slot, MessageKey> = {
	early: 'home.greetEarly',
	morning: 'home.greetMorning',
	afternoon: 'home.greetAfternoon',
	evening: 'home.greetEvening',
	late: 'home.greetLate'
};

/** Run-name easter eggs, checked in order. */
const RUN_EGGS: [RegExp, MessageKey][] = [
	[/final/i, 'home.greetFinal'],
	[/fix|retry|v[2-9]/i, 'home.greetRetry'],
	[/debug|sanity|tmp/i, 'home.greetDebug'],
	[/baseline/i, 'home.greetBaseline'],
	[/ablat/i, 'home.greetAblation']
];

/** A message's lines, one greeting each. */
const linesOf = (message: string) => message.split('\n');

/** By month, once in a while (Taiwan's seasons). */
function season(month: number): string[] {
	if (month === 2) return [t('home.greetSpring')];
	if (month === 4) return [t('home.greetPlumRain')];
	if (month >= 5 && month <= 7) return [t('home.greetSummer')];
	if (month === 9) return [t('home.greetAutumn')];
	if (month === 11 || month <= 1) return [t('home.greetWinter')];
	return [];
}

/** Each day's own lines, mixed in with the time of day's; late night keeps its own. */
function weekday(day: number, slot: Slot): string[] {
	if (slot === 'late') return [];
	const lines = [linesOf(t('home.greetWeekday'))[day]];
	if (day === 1 && (slot === 'early' || slot === 'morning'))
		lines.push(t('home.greetMondayMorning'));
	if (day === 5) lines.push(t('home.greetFriday'));
	if (day === 5 && (slot === 'afternoon' || slot === 'evening'))
		lines.push(t('home.greetFridayNight'));
	if (day === 6) lines.push(t('home.greetSaturday'));
	if (day === 0) lines.push(t('home.greetSunday'));
	return lines;
}

function liveLines(live: GreetingContext['live']): string[] {
	const n = live.length;
	if (n === 0) return linesOf(t('home.greetQuiet'));
	// A run past two days earns a line of its own.
	const days = Math.floor(Math.max(...live.map((r) => r.runtime)) / 86_400);
	if (days >= 2) {
		const day = days + 1;
		const long = t(days >= 7 ? 'home.greetWeekLong' : 'home.greetDaysLong', { day });
		return [...linesOf(long), t('home.greetInFlight', { n })];
	}
	if (n < 5) return [t('home.greetInFlight', { n })];
	return linesOf(t(n >= 20 ? 'home.greetVeryBusy' : 'home.greetBusy', { n }));
}

function fill(line: string, name: string | null): string {
	return name ? line.replaceAll('{name}', name) : line.replace(/(,? |，)\{name\}/g, '');
}

/** A stable pick: the same seed gives the same line, so a reload doesn't change it. */
function pick(lines: string[], seed: string): string {
	let h = 2166136261;
	for (let i = 0; i < seed.length; i++) h = Math.imul(h ^ seed.charCodeAt(i), 16777619);
	return lines[(h >>> 0) % lines.length];
}

export function greeting(ctx: GreetingContext): Greeting {
	const { now, name } = ctx;
	const h = now.getHours();
	const slot: Slot =
		h < 5
			? 'late'
			: h < 9
				? 'early'
				: h < 12
					? 'morning'
					: h < 18
						? 'afternoon'
						: h < 22
							? 'evening'
							: 'late';
	const seed = `${now.getFullYear()}-${now.getMonth() + 1}-${now.getDate()}|${slot}`;
	const say = (message: string | string[], egg = false): Greeting => {
		const lines = typeof message === 'string' ? linesOf(message) : message;
		// A line that opens on the name says nothing without it.
		const usable = name ? lines : lines.filter((l) => !l.startsWith('{name}'));
		return { text: fill(pick(usable, seed), name), egg };
	};

	if (ctx.lastVisit === null) return say(t('home.greetFirst'));

	if (!ctx.eggToday) {
		const date = DATES[`${now.getMonth() + 1}-${now.getDate()}`];
		if (date) return say(t(date), true);
		const moon = LUNAR[`${now.getFullYear()}-${now.getMonth() + 1}-${now.getDate()}`];
		if (moon) return say(t(moon), true);
		if (h === 3) return say(t('home.greetThreeAm'), true);
		for (const [pattern, key] of RUN_EGGS) {
			if (ctx.live.some((r) => pattern.test(r.name))) return say(t(key), true);
		}
		if (ctx.roll < 0.01) return say(t('home.greetHello'), true);
	}

	const away = now.getTime() - ctx.lastVisit;
	if (away >= 14 * DAY) return say(t('home.greetLongAway'));
	if (away >= 3 * DAY) return say(t('home.greetAway'));

	// What came in while away comes first: it's news.
	const landed = ctx.landed ?? 0;
	if (landed > 0) return say(t('home.greetLanded', { n: landed }));

	return say([
		...linesOf(t(TIME[slot])),
		// Lines that only make sense when something is actually running.
		...(slot === 'late' && ctx.live.length > 0 ? linesOf(t('home.greetLateLive')) : []),
		...weekday(now.getDay(), slot),
		...liveLines(ctx.live),
		// Now and then, in among the rest: dry, never more than a nod.
		...linesOf(t('home.greetNods')),
		...season(now.getMonth())
	]);
}
