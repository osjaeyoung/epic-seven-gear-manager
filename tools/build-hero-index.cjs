'use strict';

// Regenerate the index from the bundled public roster and pinned Fribbels data:
//   node tools/build-hero-index.cjs
// A refresh takes a complete public-list JSON response and its observation date:
//   node tools/build-hero-index.cjs --capture public-list.json --date YYYY-MM-DD --revision <commit>
// Supply --fribbels file.json and --translations file.json to run offline.
const fs = require('node:fs/promises');
const path = require('node:path');
const {parseArgs} = require('node:util');

const rosterPath = path.join(__dirname, 'epic7coach-roster.json');
const indexPath = path.join(__dirname, '../engine/hero-index.json');
const rosterUrl = 'https://epic7coach.com/api/heroes/public-list';

async function readJson(file, url) {
  if (file) return JSON.parse((await fs.readFile(file, 'utf8')).replace(/^\uFEFF/, ''));
  const response = await fetch(url, {signal: AbortSignal.timeout(30000)});
  if (!response.ok) throw new Error(`HTTP ${response.status} ${url}`);
  return response.json();
}

function projectCoachPage(page, date, fribbelsRevision) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date || '')) throw new Error('--capture requires --date YYYY-MM-DD');
  if (!Array.isArray(page.heroes) || !page.heroes.length || page.page !== 1 ||
      page.has_more !== false || page.heroes.length !== page.total)
    throw new Error('Expected a complete public roster; partial pages cannot replace the snapshot.');
  const heroes = page.heroes.map(h => ({
    id:h.code, name:h.name_ko, en:h.name_en, element:h.attribute, role:h.role, rarity:h.star
  })).sort((a,b) => a.id.localeCompare(b.id, 'en'));
  return {asOf:date, source:rosterUrl, fribbelsRevision, heroes};
}

function indexById(rows) {
  const result = new Map();
  for (const hero of rows) {
    if (!/^[cm]\d{4,}$/.test(hero.id) || result.has(hero.id) ||
        ![hero.en, hero.element, hero.role].every(s => typeof s === 'string' && s.trim()) ||
        !Number.isInteger(hero.rarity) || hero.rarity < 1 || hero.rarity > 6)
      throw new Error('Invalid or duplicate hero record: ' + hero.id);
    result.set(hero.id, hero);
  }
  return result;
}

function merge(roster, fribbels, translations, sources) {
  const coach = indexById(roster.heroes);
  const optimizer = indexById(Object.values(fribbels).map(h => ({
    id:h.code, name:translations[h.name], en:h.name, element:h.attribute, role:h.role, rarity:h.rarity
  })));
  const ids = [...new Set([...coach.keys(), ...optimizer.keys()])].sort();
  const heroes = ids.map(id => {
    const c = coach.get(id), f = optimizer.get(id);
    if (c && !c.name) throw new Error('Missing Korean name: ' + id);
    if (c && f && (c.element !== f.element || c.role !== f.role || c.rarity !== f.rarity))
      throw new Error('Conflicting hero metadata: ' + id);
    // Fribbels abbreviates Bomb Model Kanna to 카논. Her official name appears
    // in the publisher's announcement: https://newsroom.smilegate.com/news/1669270724
    const name = (id === 'c1097' && c?.name) || f?.name || c?.name || f.en;
    const {en, element, role, rarity} = f || c;
    const aliases = [...new Set([c?.name, f?.name, c?.en, f?.en])].filter(s => s && s !== name && s !== en);
    return {id, name, en, aliases, element, role, rarity};
  });
  return {schemaVersion:1, asOf:roster.asOf, sources, heroes};
}

// One row per line gives maintainers a small reviewable diff at each refresh.
function format(data) {
  const {heroes, ...meta} = data;
  const head = JSON.stringify(meta, null, 2).slice(0, -2);
  return head + ',\n  "heroes": [\n' + heroes.map(h => '    ' + JSON.stringify(h)).join(',\n') + '\n  ]\n}\n';
}

async function main() {
  const options = Object.fromEntries(['capture','date','revision','fribbels','translations','out'].map(k => [k, {type:'string'}]));
  const {values} = parseArgs({options});
  const roster = values.capture ?
    projectCoachPage(await readJson(values.capture), values.date, values.revision) : await readJson(rosterPath);
  const commit = values.revision || roster.fribbelsRevision;
  if (!/^[a-f0-9]{40}$/i.test(commit)) throw new Error('Use a full immutable Fribbels commit SHA.');
  const raw = `https://raw.githubusercontent.com/fribbels/Fribbels-Epic-7-Optimizer/${commit}/data/`;
  const sources = {epic7Coach:rosterUrl, fribbels:raw+'cache/herodata.json', koreanNames:raw+'locales/ko/translation.json'};
  const [fribbels, translations] = await Promise.all([
    readJson(values.fribbels, sources.fribbels), readJson(values.translations, sources.koreanNames)
  ]);
  const index = merge(roster, fribbels, translations, sources);
  if (values.capture) await fs.writeFile(rosterPath, format(roster));
  await fs.writeFile(values.out || indexPath, format(index));
  console.log(`Epic7Coach ${roster.heroes.length}, Fribbels ${Object.keys(fribbels).length}, unique ${index.heroes.length}`);
}

main().catch(error => { console.error(error.message); process.exitCode=1; });
