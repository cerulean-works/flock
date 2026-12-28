/** `1,234`: the same digits and grouping in every language the app has. */
export const num = (n: number) => n.toLocaleString('en-US');

/** `1 run`, `1,234 runs`, for the English messages. */
export const count = (n: number, one: string, many = `${one}s`) =>
	`${num(n)} ${n === 1 ? one : many}`;
