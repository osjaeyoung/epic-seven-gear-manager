'use strict';
// Independent public upstream for new heroes and missing upload summaries.
// Persist per-set medians only. Individual builds are discarded in memory.
const fs = require('node:fs');
const path = require('node:path');
const { setTimeout: delay } = require('node:timers/promises');
const { normalizePieces } = require('./make-public-builds.cjs');
const endpoint = 'https://krivpfvxi0.execute-api.us-west-2.amazonaws.com/dev/getBuilds';
const stats = { atk: 'atk', hp: 'hp', def: 'def', spd: 'spd', crit: 'chc', cdmg: 'chd', eff: 'eff', res: 'efr' };
// Broad import sanity limits. Preserve real overcapped crit/CD values from uploads.
const limits = { atk: [100,15000], hp: [1000,100000], def: [100,8000], spd: [25,600],
  chc: [0,300], chd: [100,700], eff: [0,750], efr: [0,750] };
function median(values) {
  values.sort((a, b) => a - b);
  const mid = Math.floor(values.length / 2);
  return values.length % 2 ? values[mid] : (values[mid-1] + values[mid]) / 2;
}
function aggregate(id, samples) {
  const groups = new Map();
  for (const row of samples) {
    if (row.unitCode !== id || !Object.entries(limits).every(([s, [min, max]]) =>
      Number.isFinite(row[s]) && row[s] >= min && row[s] <= max)) continue;
    const pieces = normalizePieces(row.sets || {});
    if (!pieces.length) continue;
    const key = JSON.stringify(pieces);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(row);
  }
  return [...groups].map(([key, rows]) => ({
    sets: JSON.parse(key), count: rows.length,
    median: Object.fromEntries(Object.entries(stats).map(([k,v]) => [k,median(rows.map(r => r[v]))])),
  })).sort((a,b) => b.count - a.count);
}
async function loadHero(h) {
  for (let attempt = 1; attempt <= 3; attempt++) {
    const response = await fetch(endpoint, {
      method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8' },
      body: h.en, signal: AbortSignal.timeout(30000),
    });
    if (response.ok) {
      const data = await response.json();
      if (!Array.isArray(data.data)) throw Error(h.id + ' unexpected public library response');
      return aggregate(h.id, data.data);
    }
    if (response.status < 500 && response.status !== 429 || attempt === 3)
      throw Error(h.id + ' Fribbels HTTP ' + response.status);
    await delay(Math.max(attempt * 1200, (Number(response.headers.get('retry-after')) || 0) * 1000));
  }
}
async function main(coachCache, libraryCache) {
  if (!coachCache || !libraryCache) throw Error('Pass Coach and Fribbels cache directories.');
  fs.mkdirSync(libraryCache, { recursive: true });
  const index = require('../engine/hero-index.json');
  const queue = index.heroes.filter(h => {
    const f = path.join(coachCache, h.id + '.json');
    return !fs.existsSync(path.join(libraryCache, h.id + '.json')) &&
      (!fs.existsSync(f) || !JSON.parse(fs.readFileSync(f, 'utf8')).profiles.length);
  });
  let next = 0;
  const failures = [];
  async function worker() {
    while (next < queue.length) {
      const h = queue[next++];
      let profiles;
      try { profiles = await loadHero(h); }
      catch (error) { failures.push(h.id + ': ' + error.message); continue; }
      const source = 'https://fribbels.github.io/e7/hero-library.html?hero=' + encodeURIComponent(h.en);
      const record = { id: h.id, fetched: new Date().toISOString().slice(0,10), source, profiles, rta: [], periodEnd: null };
      fs.writeFileSync(path.join(libraryCache, h.id + '.json'), JSON.stringify(record));
      await delay(300);
    }
  }
  await Promise.all([worker(),worker()]);
  if (failures.length) throw Error(failures.join('\n'));
  console.log(queue.length + ' public upstream hero libraries checked.');
}
module.exports = { aggregate };
if (require.main === module) main(...process.argv.slice(2)).catch(error => {console.error(error.message);process.exitCode=1;});
