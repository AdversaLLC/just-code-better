// Runs the ORIGINAL JS/TS module on recorded-form cases and writes what each call did.
// usage: node harness_js.cjs MODULE CASES.jsonl OUT.jsonl
const fs = require('fs');
const path = require('path');
const util = require('util');
const [modPath, casesPath, outPath] = process.argv.slice(2);

// --pin-clock: the clock starts at a fixed epoch and ticks 1ms per reading; Math.random is a
// seeded generator. Both reset before every call, so the recording does not depend on case order.
const PINNED = process.argv.includes('--pin-clock');
const EPOCH = 1700000000000;
let pinT = EPOCH, rngState = 0;
function tick() { pinT += 1; return pinT; }
function resetPins() {
  if (!PINNED) return;
  pinT = EPOCH;
  rngState = 0x2545F491;
}
if (PINNED) {
  process.env.TZ = 'UTC';
  Math.random = () => { // xorshift32, deterministic
    rngState ^= rngState << 13; rngState >>>= 0;
    rngState ^= rngState >>> 17;
    rngState ^= rngState << 5; rngState >>>= 0;
    return rngState / 4294967296;
  };
  const RealDate = Date;
  const PinnedDate = class extends RealDate {
    constructor(...a) { if (a.length === 0) { super(tick()); } else { super(...a); } }
    static now() { return tick(); }
  };
  // eslint-disable-next-line no-global-assign
  Date = PinnedDate;
  globalThis.Date = PinnedDate;
  if (typeof performance !== 'undefined') performance.now = () => tick() - EPOCH;
}

function enc(v) {
  if (v === undefined) return { $undefined: true };
  if (v === null || typeof v === 'boolean' || typeof v === 'string') return v;
  if (typeof v === 'number') {
    if (Number.isNaN(v)) return { $num: 'NaN' };
    if (!Number.isFinite(v)) return { $num: v > 0 ? 'Infinity' : '-Infinity' };
    if (Object.is(v, -0)) return { $num: '-0' };
    return v;
  }
  if (typeof v === 'bigint') throw new Error('bigint cannot be recorded');
  if (Array.isArray(v)) return v.map(enc);
  if (v instanceof Set) return { $set: [...v].map(enc).sort((a, b) => (JSON.stringify(a) < JSON.stringify(b) ? -1 : 1)) };
  if (v instanceof Uint8Array) return { $bytes: [...v] };
  if (typeof v === 'object' && (v.constructor === Object || Object.getPrototypeOf(v) === null)) {
    const o = {};
    for (const k of Object.keys(v)) o[k] = enc(v[k]);
    const keys = Object.keys(o);
    if (keys.length === 1 && ['$num', '$tuple', '$set', '$bytes', '$undefined', '$dict', '$object'].includes(keys[0])) return { $object: o };
    return o;
  }
  throw new Error('cannot record a value of type ' + (v && v.constructor ? v.constructor.name : typeof v));
}
function dec(j) {
  if (Array.isArray(j)) return j.map(dec);
  if (j && typeof j === 'object') {
    const ks = Object.keys(j);
    if (ks.length === 1) {
      const k = ks[0], v = j[k];
      if (k === '$num') return { NaN: NaN, Infinity: Infinity, '-Infinity': -Infinity, '-0': -0 }[v];
      if (k === '$set') return new Set(v.map(dec));
      if (k === '$bytes') return Uint8Array.from(v);
      if (k === '$undefined') return undefined;
      if (k === '$object') { const o = {}; for (const a of Object.keys(v)) o[a] = dec(v[a]); return o; }
    }
    const o = {};
    for (const k of ks) o[k] = dec(j[k]);
    return o;
  }
  return j;
}

async function load(p) {
  p = path.resolve(p);
  if (/\.(ts|mts)$/.test(p)) {
    function requireTsInner() {
  try { return require('typescript'); } catch (e) {}
  try {
    const root = require('child_process').execSync('npm root -g', { encoding: 'utf8' }).trim();
    return require(require('path').join(root, 'typescript'));
  } catch (e) { return null; }
}
    const ts = requireTsInner();
    const out = ts.transpileModule(fs.readFileSync(p, 'utf8'),
      { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
    const tmp = path.join(path.dirname(p), '.just-code-better-' + path.basename(p) + '.cjs');
    fs.writeFileSync(tmp, out);
    try { return require(tmp); } finally { fs.unlinkSync(tmp); }
  }
  try { return require(p); } catch (e) {
    if (e && (e.code === 'ERR_REQUIRE_ESM' || /Cannot use import statement|Unexpected token 'export'/.test(String(e.message))))
      return await import(require('url').pathToFileURL(p).href);
    throw e;
  }
}

function once(fn, c) {
  resetPins();
  const args = dec(c.args);
  const before = JSON.stringify(enc(args));
  let out = '';
  const w = process.stdout.write;
  const res = {};
  process.stdout.write = (s) => { out += String(s); return true; };
  const log = console.log;
  console.log = (...a) => { out += util.format(...a) + '\n'; };
  try {
    let r, threw = false;
    try { r = fn(...args); }
    catch (e) { threw = true; res.throw = { class: (e && e.constructor && e.constructor.name) || 'Error', message: String(e && e.message) }; }
    if (!threw) res.ok = enc(r); // outside the catch: an unrecordable result is not an error the original raised
  } finally { process.stdout.write = w; console.log = log; }
  const after = JSON.stringify(enc(args));
  if (after !== before) res.args_after = JSON.parse(after);
  if (out) res.stdout = out;
  return res;
}

(async () => {
  const mod = await load(modPath);
  const lines = fs.readFileSync(casesPath, 'utf8').split('\n').filter(l => l.trim());
  const outLines = [];
  for (const line of lines) {
    const c = JSON.parse(line);
    const r = { id: c.id };
    try {
      const fn = mod[c.fn] || (mod.default && mod.default[c.fn]);
      const a = once(fn, c), b = once(fn, c);
      if (JSON.stringify(a) !== JSON.stringify(b)) r.unstable = true; else Object.assign(r, a);
    } catch (e) { r.unrecordable = String(e && e.message); }
    outLines.push(JSON.stringify(r));
  }
  fs.writeFileSync(outPath, outLines.join('\n') + '\n');
})();
