/** Small JS original to port. */
/**
 * @param {number} x
 * @param {number} lo
 * @param {number} hi
 * @returns {number}
 */
function clamp(x, lo, hi) {
  if (lo > hi) throw new RangeError('lo > hi');
  return Math.max(lo, Math.min(hi, x));
}
/** @param {string} s */
function capitalize(s) {
  return s.length === 0 ? s : s[0].toUpperCase() + s.slice(1);
}
/** @param {number[]} xs */
function sum(xs) {
  let t = 0;
  for (const x of xs) t += x;
  return t;
}
/** @param {number} n */
function half(n) {
  return n / 2;
}
module.exports = { clamp, capitalize, sum, half };
