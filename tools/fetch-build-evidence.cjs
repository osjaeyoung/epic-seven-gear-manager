'use strict';
// Cache only public aggregate equipment and RTA statistics. No account input.
const fs = require('node:fs');
const path = require('node:path');
const { setTimeout: delay } = require('node:timers/promises');
const api = 'https://epic7coach.com/api/heroes';

async function readPublic(url) {
  for (let attempt = 1; attempt <= 4; attempt++) {
    let res;
    try {
      res = await fetch(url, { signal: AbortSignal.timeout(18000) });
    } catch (error) {
      if (attempt === 4) throw Error(url + ': ' + error.message);
      await delay(attempt * 1500);
      continue;
    }
    if (res.status === 404) return null;
    if (res.ok) return res.json();
    if (res.status !== 429 && res.status < 500) throw Error(url + ' HTTP ' + res.status);
    await delay(Math.max(attempt * 1500, Number(res.headers.get('retry-after')) * 1000 || 0));
  }
  throw Error('Public API unavailable: ' + url);
}

async function fetchEvidence(directory) {
  if (!directory) throw Error('Pass an external cache directory.');
  fs.mkdirSync(directory, { recursive: true });
  const index = await readPublic(api + '/public-list?limit=1000');
  if (!index || index.has_more || index.heroes.length !== index.total) throw Error('Incomplete public roster');
  const queue = index.heroes.map(hero => hero.code);
  let next = 0;
  async function worker() {
    while (next < queue.length) {
      const id = queue[next++];
      if (!/^c\d+$/.test(id)) throw Error('Unexpected hero ID: ' + id);
      const file = path.join(directory, id + '.json');
      if (fs.existsSync(file)) continue;
      const target = await readPublic(api + '/' + id + '/target-stats');
      const builds = await readPublic(api + '/' + id + '/build-summary');
      const stats = target?.heroes?.[id];
      const matches = builds?.heroes?.find(row => row.hero_id === id);
      const result = {
        id, fetched: new Date().toISOString().slice(0, 10),
        profiles: (stats?.profiles || []).map(p => ({
          sets: p.items.map(i => ({ set: i.value, pieces: i.pieces })),
          count: p.sampleCount,
          median: Object.fromEntries(Object.entries(p.stats).map(([k, v]) => [k, v.median])),
        })),
        rta: matches?.set_builds || [],
        periodEnd: builds?.meta?.range_end || null,
      };
      fs.writeFileSync(file + '.partial', JSON.stringify(result));
      fs.renameSync(file + '.partial', file);
      await delay(100);
    }
  }
  await Promise.all(Array.from({ length: 3 }, worker));
  console.log(queue.length + ' public hero IDs checked.');
}

if (require.main === module) fetchEvidence(process.argv[2]).catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
