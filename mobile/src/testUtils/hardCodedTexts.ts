import ts from 'typescript';

/** Props whose value is always shown or read aloud. */
const VISIBLE = /^(title|subtitle|label|text|placeholder|emptyText|confirmTitle|cancelTitle|headerBackTitle|accessibilityLabel|accessibilityHint|dialogTitle)$/;
const LETTERS = /\p{L}/u;
/** "Sign in", "Doctor" or a word in another script, but not "arrow-back", "GET" or "patient_id". */
const LOOKS_LIKE_TEXT = /\p{L}{2,}[,.!?:]? \p{L}|^\s*\p{Lu}\p{Ll}+[.!?:]?\s*$|[^\p{Script=Latin}\P{L}]/u;

/**
 * The texts in the source of a screen that are not in strings.ts: "line: text". Not for types, names of modules,
 * errors for developers and what only a development build shows.
 */
export function hardCodedTexts(file: string, source: string, allowed: string[] = []): string[] {
  const root = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const found: string[] = [];
  const report = (node: ts.Node, text: string) => {
    if (allowed.includes(text)) return;
    found.push(`${root.getLineAndCharacterOfPosition(node.getStart()).line + 1}: ${text.trim()}`);
  };

  const visit = (node: ts.Node, visible = false): void => {
    if (ts.isImportDeclaration(node) || ts.isExportDeclaration(node) || ts.isTypeNode(node)) return;
    if (ts.isThrowStatement(node)) return;
    if (ts.isBinaryExpression(node) && node.left.getText() === '__DEV__') return;
    // t('key'), and comparisons and lookups such as item === 'past' or params['id'].
    if (ts.isCallExpression(node) && node.expression.getText() === 't') {
      node.arguments.slice(1).forEach((part) => visit(part));
      return;
    }
    if (ts.isJsxText(node)) {
      if (LETTERS.test(node.text)) report(node, node.text);
      return;
    }
    if (ts.isJsxAttribute(node) || ts.isPropertyAssignment(node)) {
      const shown = ts.isJsxAttribute(node) && VISIBLE.test(node.name.getText());
      if (node.initializer) visit(node.initializer, shown);
      return;
    }
    if (ts.isStringLiteralLike(node) || ts.isTemplateHead(node) || ts.isTemplateMiddleOrTemplateTail(node)) {
      const direct = visible && !ts.isBinaryExpression(node.parent) && LETTERS.test(node.text);
      if (direct || LOOKS_LIKE_TEXT.test(node.text)) report(node, node.text);
      return;
    }
    ts.forEachChild(node, (child) => visit(child, visible && !ts.isCallExpression(node)));
  };
  visit(root);
  return found;
}
