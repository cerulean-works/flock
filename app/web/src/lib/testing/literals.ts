import { parse } from 'svelte/compiler';
import ts from 'typescript';

/** Text a reader would see that is written in the code, or a message read too early. */
export interface Finding {
	kind: 'literal' | 'early';
	text: string;
}

/** Attributes whose plain value people read or hear. */
const READ =
	/^(aria-(label|description|roledescription|valuetext|placeholder)|title|label|placeholder|alt|description|hint|empty|message|heading|caption|summary|note|confirmLabel|submit|noun|unit)$/;
/** Properties whose value is never read by people. */
const QUIET = /^(class|className|style|id|href|src|icon|variant|type|key|code|value|name|slug)$/;
/** Calls whose text is for developers, or for the browser. */
const DEVELOPER =
	/^(console\.\w+|Error|TypeError|RangeError|matchMedia|querySelector(All)?|addEventListener|removeEventListener|getContext|resolve|t|\w*\.(includes|startsWith|endsWith|matches|closest|querySelector(All)?|addEventListener|removeEventListener|get|set|has|getPropertyValue|split|join))$/;

const letters = (s: string) => /\p{L}{2,}/u.test(s);

/** A Tailwind class list, or CSS: most of its words carry a dash, a colon, a bracket or a digit. */
function css(s: string) {
	const words = s.trim().split(/\s+/);
	const coded = words.filter((w) => /^[!\w*@&[-]*[-:[/(][^\s]*[\w\])%,;]$/.test(w));
	return coded.length * 3 >= words.length;
}

/** A string in a script that reads as words: a capitalized one, or two in a row. */
const words = (s: string) =>
	(/^[A-Z][a-z]+([ ’,.…:?!]|$)/.test(s.trim()) || /[a-z]{2,} [a-z]{2,}/.test(s)) && !css(s);

/** Whether the code around a string shows that it isn't drawn. */
function unseen(node: ts.Node): boolean {
	const { parent } = node;
	if (ts.isBinaryExpression(parent)) return /^[!=]==?$|^in$/.test(parent.operatorToken.getText());
	if (ts.isCaseClause(parent) || ts.isElementAccessExpression(parent)) return true;
	if (ts.isPropertyAssignment(parent))
		return parent.name === node || QUIET.test(parent.name.getText().replaceAll("'", ''));
	if (ts.isCallExpression(parent) || ts.isNewExpression(parent))
		return DEVELOPER.test(parent.expression.getText());
	return false;
}

function script(code: string, moduleLevel: boolean): Finding[] {
	const found: Finding[] = [];
	const tree = ts.createSourceFile('code.ts', code, ts.ScriptTarget.Latest, true);
	const visit = (node: ts.Node, early: boolean) => {
		if (ts.isImportDeclaration(node) || ts.isExportDeclaration(node) || ts.isTypeNode(node)) return;
		if (ts.isCallExpression(node) && early && node.expression.getText() === 't')
			found.push({ kind: 'early', text: node.getText() });
		if (ts.isStringLiteralLike(node) && words(node.text) && !unseen(node))
			found.push({ kind: 'literal', text: node.text });
		if (ts.isTemplateExpression(node) && !unseen(node)) {
			const text = [node.head, ...node.templateSpans.map((s) => s.literal)]
				.map((part) => part.text)
				.join('{}');
			if (words(text) || (/\{\} [a-z]{2,}|[a-z]{2,} \{\}/.test(text) && !css(text)))
				found.push({ kind: 'literal', text });
		}
		// What a function or an instance's field holds runs later, when there is a reader.
		const later = ts.isFunctionLike(node) || ts.isPropertyDeclaration(node);
		ts.forEachChild(node, (child) => visit(child, early && !later));
	};
	visit(tree, moduleLevel);
	return found;
}

type Tree = Record<string, unknown> & { type?: string; start: number; end: number };

/** What a `.ts` or `.svelte` file says to its readers outside the message files. */
export function literals(file: string, code: string): Finding[] {
	if (!file.endsWith('.svelte')) return script(code, true);
	const found: Finding[] = [];
	const expression = (node: Tree) => script(`(${code.slice(node.start, node.end)})`, false);
	const ast = parse(code, { modern: true });
	for (const part of [ast.module, ast.instance]) {
		if (!part) continue;
		const { start, end } = part.content as unknown as Tree;
		found.push(...script(code.slice(start, end), part === ast.module));
	}

	const visit = (node: unknown): void => {
		if (Array.isArray(node)) return node.forEach(visit);
		if (!node || typeof node !== 'object') return;
		const { type, ...rest } = node as Tree;
		if (type === 'Text') {
			const text = String(rest.data).replace(/\s+/g, ' ').trim();
			if (letters(text)) found.push({ kind: 'literal', text });
		} else if (type === 'Attribute') {
			const name = String(rest.name);
			if (QUIET.test(name)) return;
			const parts = [rest.value].flat() as Tree[];
			for (const part of parts) {
				if (part.type === 'ExpressionTag') found.push(...expression(part.expression as Tree));
				else if (part.type === 'Text' && READ.test(name) && letters(String(part.data)))
					found.push({ kind: 'literal', text: String(part.data) });
			}
		} else if (type === 'StyleDirective') {
			return;
		} else if (type && /Expression$|Literal$/.test(type)) {
			found.push(...expression(node as Tree));
		} else {
			for (const [key, value] of Object.entries(rest))
				if (key !== 'metadata' && key !== 'loc') visit(value);
		}
	};
	visit(ast.fragment);
	return found;
}
