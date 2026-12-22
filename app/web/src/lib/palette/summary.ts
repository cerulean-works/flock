/** Longest description text the palette scores; the scorer's cost grows with the text. */
export const SUMMARY_MAX = 200;

/**
 * The part of a project's description the palette searches: its first sentence (or line), at
 * most `SUMMARY_MAX` characters, with Markdown heading and emphasis marks dropped. Scoring a whole
 * description cost up to 488 ms a key on an 8,823-character one.
 */
export function searchSummary(description: string): string {
	const text = description.replace(/^[\s#>*_-]+/, '');
	const end = text.search(/[.!?](\s|$)|\n/);
	const sentence = end === -1 ? text : text.slice(0, end);
	return sentence.replace(/[*_`]/g, '').trim().slice(0, SUMMARY_MAX).trimEnd();
}
