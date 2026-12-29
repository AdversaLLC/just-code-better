function requireTs() {
  try { return require('typescript'); } catch (e) {}
  try {
    const root = require('child_process').execSync('npm root -g', { encoding: 'utf8' }).trim();
    return require(require('path').join(root, 'typescript'));
  } catch (e) { return null; }
}
const t = requireTs();
if (!t) process.exit(1);
console.log(t.version);
