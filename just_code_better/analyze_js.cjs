// Reads one JS/TS file with the TypeScript compiler API and prints its exported functions as JSON.
// usage: node analyze_js.cjs FILE
const fs = require('fs');
const path = require('path');
let tsWhy = '';
function requireTs() {
  try { return require('typescript'); } catch (e) { tsWhy += ' local: ' + e.message.split('\n')[0]; }
  try {
    const root = require('child_process').execSync('npm root -g', { encoding: 'utf8' }).trim();
    return require(require('path').join(root, 'typescript'));
  } catch (e) { tsWhy += ' global: ' + e.message.split('\n')[0]; return null; }
}
const ts = requireTs();
if (!ts) {
  console.log(JSON.stringify({ error: 'the typescript package is not installed (npm i -g typescript@6):' + tsWhy }));
  process.exit(0);
}
const file = process.argv[2];
const text = fs.readFileSync(file, 'utf8');
const sf = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true);
const K = ts.SyntaxKind;

function spec(t) {
  if (!t) return 'any';
  switch (t.kind) {
    case K.StringKeyword: return 'str';
    case K.NumberKeyword: return 'float';
    case K.BooleanKeyword: return 'bool';
    case K.ArrayType: return 'list[' + spec(t.elementType) + ']';
    case K.TypeReference: {
      const n = t.typeName.getText();
      if ((n === 'Array' || n === 'ReadonlyArray') && t.typeArguments && t.typeArguments.length === 1)
        return 'list[' + spec(t.typeArguments[0]) + ']';
      return 'any';
    }
    case K.ParenthesizedType: return spec(t.type);
    case K.TypeOperator: return t.operator === K.ReadonlyKeyword ? spec(t.type) : 'any';
    case K.UnionType: {
      const rest = [];
      let nullable = false;
      for (const m of t.types) {
        if (m.kind === K.UndefinedKeyword || (m.kind === K.LiteralType && m.literal.kind === K.NullKeyword)) nullable = true;
        else rest.push(m);
      }
      let inner = 'any';
      if (rest.length === 1) inner = spec(rest[0]);
      else if (rest.length > 1 && rest.every(m => m.kind === K.LiteralType && m.literal.kind === K.StringLiteral))
        inner = 'lit[' + JSON.stringify(rest.map(m => m.literal.text)) + ']';
      return nullable ? 'opt[' + inner + ']' : inner;
    }
    case K.LiteralType:
      return t.literal.kind === K.StringLiteral ? 'lit[' + JSON.stringify([t.literal.text]) + ']' : 'any';
    default: return 'any';
  }
}

function jsdocType(param) {
  try {
    const tags = ts.getJSDocParameterTags(param);
    if (tags.length && tags[0].typeExpression) return spec(tags[0].typeExpression.type);
  } catch (e) { /* no JSDoc */ }
  return null;
}

function describe(name, node) {
  const params = [];
  let refused = null;
  if (node.modifiers && node.modifiers.some(m => m.kind === K.AsyncKeyword)) refused = 'async: the call returns a promise';
  if (node.asteriskToken) refused = 'generator: a lazy iterator';
  for (const p of node.parameters) {
    if (p.dotDotDotToken) refused = refused || 'rest parameter';
    if (p.name.kind !== K.Identifier) { refused = refused || 'destructured parameter'; continue; }
    let t = p.type ? spec(p.type) : (jsdocType(p) || 'any');
    if (!p.type && !jsdocType(p) && p.initializer) {
      if (p.initializer.kind === K.NumericLiteral) t = 'float';
      else if (p.initializer.kind === K.StringLiteral) t = 'str';
      else if (p.initializer.kind === K.TrueKeyword || p.initializer.kind === K.FalseKeyword) t = 'bool';
    }
    params.push({ name: p.name.text, type: t, has_default: !!(p.initializer || p.questionToken) });
  }
  let raises = 0;
  (function walk(n) { if (n.kind === K.ThrowStatement) raises++; ts.forEachChild(n, walk); })(node);
  const a = sf.getLineAndCharacterOfPosition(node.getStart()).line + 1;
  const b = sf.getLineAndCharacterOfPosition(node.getEnd()).line + 1;
  return { name, params, line_start: a, line_end: b, raises, refused, returns: node.type ? spec(node.type) : 'any' };
}

const fns = {};
const exportedNames = new Set();
const decls = {};
const isExported = n => n.modifiers && n.modifiers.some(m => m.kind === K.ExportKeyword);

ts.forEachChild(sf, node => {
  if (node.kind === K.FunctionDeclaration && node.name) {
    decls[node.name.text] = node;
    if (isExported(node)) exportedNames.add(node.name.text);
  } else if (node.kind === K.VariableStatement) {
    for (const d of node.declarationList.declarations) {
      if (d.name.kind === K.Identifier && d.initializer &&
          (d.initializer.kind === K.ArrowFunction || d.initializer.kind === K.FunctionExpression)) {
        decls[d.name.text] = d.initializer;
        if (isExported(node)) exportedNames.add(d.name.text);
      }
    }
  } else if (node.kind === K.ExpressionStatement && node.expression.kind === K.BinaryExpression &&
             node.expression.operatorToken.kind === K.EqualsToken) {
    const l = node.expression.left.getText(), r = node.expression.right;
    let m;
    if ((m = /^(?:module\.)?exports\.(\w+)$/.exec(l))) {
      if (r.kind === K.Identifier && decls[r.text]) { decls[m[1]] = decls[r.text]; exportedNames.add(m[1]); }
      else if (r.kind === K.FunctionExpression || r.kind === K.ArrowFunction) { decls[m[1]] = r; exportedNames.add(m[1]); }
    } else if (l === 'module.exports' && r.kind === K.ObjectLiteralExpression) {
      for (const p of r.properties) {
        if (p.kind === K.ShorthandPropertyAssignment) exportedNames.add(p.name.text);
        else if (p.kind === K.PropertyAssignment && p.initializer.kind === K.Identifier) {
          decls[p.name.getText()] = decls[p.initializer.text]; exportedNames.add(p.name.getText());
        }
      }
    }
  } else if (node.kind === K.ExportDeclaration && node.exportClause && node.exportClause.elements) {
    for (const e of node.exportClause.elements) exportedNames.add(e.name.text);
  }
});

const out = [];
for (const n of exportedNames) if (decls[n]) out.push(describe(n, decls[n]));
const imports = [];
(function walk(n) {
  if (n.kind === K.ImportDeclaration) imports.push(n.moduleSpecifier.text);
  if (n.kind === K.CallExpression && n.expression.getText() === 'require' && n.arguments[0] && n.arguments[0].kind === K.StringLiteral)
    imports.push(n.arguments[0].text);
  ts.forEachChild(n, walk);
})(sf);
console.log(JSON.stringify({ functions: out, imports, lines: text.split('\n').length }));
