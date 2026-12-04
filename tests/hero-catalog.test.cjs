'use strict';

const assert = require('node:assert/strict');
const test = require('node:test');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {createHash} = require('node:crypto');
const {execFileSync} = require('node:child_process');
const {buildRoles} = require('../engine/roles.cjs');
const {sets} = require('../engine/source.cjs');
const catalog = require('../engine/hero-index.json');
const publicRoster = require('../tools/epic7coach-roster.json');
const curated = require('../engine/builds.json');
const extra = require('../engine/extra-builds.json');

const stats = new Set(['Attack', 'Defense', 'Health', 'AttackPercent', 'DefensePercent', 'HealthPercent',
  'CriticalHitChancePercent', 'CriticalHitDamagePercent', 'EffectivenessPercent', 'EffectResistancePercent', 'Speed']);
const heroById = new Map(catalog.heroes.map(hero => [hero.id, hero]));
const ownedIds = roles => roles.heroes.filter(hero => hero.owned).map(hero => hero.id).sort();
const exampleItem = (set, gear, main) => ({set, gear, level:85, main:{type:main}});

test('public roster and extended Fribbels roster keep distinct heroes and forms', () => {
  assert.equal(heroById.size, catalog.heroes.length);
  assert.equal(new Set(publicRoster.heroes.map(h => h.id)).size, publicRoster.heroes.length);
  // Detect truncated captures as well as future releases that add heroes.
  assert.ok(publicRoster.heroes.length >= 392);
  const coachIds = new Set(publicRoster.heroes.map(h => h.id));
  for (const id of coachIds) assert.ok(heroById.has(id), id);
  assert.deepEqual(catalog.heroes.filter(h => !coachIds.has(h.id)).map(h => [h.id,h.rarity]),
    [['m0063',2], ['m0171',2]]);
  const ownerByName = new Map();
  for (const h of catalog.heroes) {
    assert.ok(h.name.trim() && h.en.trim(), h.id);
    for (const name of [h.name, h.en, ...h.aliases]) {
      const key = name.normalize('NFKC').trim().toLowerCase().replace(/\s+/g, ' ');
      assert.equal(ownerByName.get(key) ?? h.id, h.id, name);
      ownerByName.set(key, h.id);
    }
  }
  for (const id of ['c1007','c2007','c1172','c5002']) assert.ok(heroById.has(id), id);
});

test('every hero profile refers to a known hero, set, main stat and stat axis', () => {
  const roles = buildRoles([]);
  const directory = new Map(roles.heroes.map(h => [h.id,h]));
  for (const p of [...curated, ...extra]) {
    const h = heroById.get(p.heroId);
    assert.ok(h, p.heroId);
    assert.ok([h.name, ...h.aliases].includes(p.heroName), p.heroId + ' ' + p.heroName);
    assert.ok(p.sets.length && p.sets.every(set => Object.hasOwn(sets,set)), p.buildName);
    assert.ok(p.primaryStats.length && p.primaryStats.every(s => p.stats.includes(s)), p.heroName);
    assert.ok(p.stats.every(s => stats.has(s)), p.heroName);
    for (const slot of ['Necklace','Ring','Boots']) {
      assert.ok(p.main[slot]?.every(s => stats.has(s)), p.heroName + ' ' + slot);
      assert.ok((p.conditionalMain?.[slot] ?? []).every(s => stats.has(s)), p.heroName + ' ' + slot);
    }
    assert.ok(directory.get(h.id).builds.some(b => b.name === p.buildName), p.heroId);
  }
  for (const h of catalog.heroes) assert.ok(directory.get(h.id).builds.length, h.name);
  for (const id of ['m0063','m0171']) {
    const builds = directory.get(id).builds;
    assert.ok(builds.every(b => b.basis === 'skill' && !b.trialEligible));
  }
});

test('each account resolves owned heroes by code first, then Korean and English aliases', () => {
  const first = buildRoles([{code:'c1007',name:'집행관 빌트레드'}, {name:'Tactical-archetype-coli'},
    {name:'밤의 연화 릴리아스'}, {name:'  tactical Archetype   COLI '}, {code:'unknown-example'}]);
  const second = buildRoles([{code:'c2007'}, {name:'프리렌'}, {name:'Bunny Girl Maid Cecilia'}]);
  assert.deepEqual(ownedIds(first), ['c1007','c5033','c5089']);
  assert.deepEqual(ownedIds(second), ['c1172','c2007','c5002']);
  assert.deepEqual(first.unrecognized, ['unknown-example']);
  assert.deepEqual(second.unrecognized, []);
  assert.deepEqual(ownedIds(buildRoles([])), []);
  const item = exampleItem('SpeedSet','Weapon','Attack');
  const inAccount = first.forItem(item).filter(r => r.heroId === 'c5033');
  const otherAccount = second.forItem(item).filter(r => r.heroId === 'c5033');
  assert.ok(inAccount.length > 0 && inAccount.every(r => r.owned));
  assert.equal(otherAccount.length, inAccount.length);
  assert.ok(otherAccount.every(r => !r.owned));
});

test('Coli only counts attack, effectiveness and speed, including on defensive helmets', () => {
  const roles = buildRoles([{code:'c5033'}]);
  const profileIds = new Set();
  for (const set of ['HitSet','ImmunitySet','SpeedSet']) {
    const fits = (gear, main) => roles.forItem(exampleItem(set,gear,main)).filter(r => r.heroId === 'c5033');
    const helmets = fits('Helmet','Health');
    assert.ok(helmets.length > 0);
    for (const role of helmets) {
      profileIds.add(role.profileId);
      assert.deepEqual(role.w, {AttackPercent:1, EffectivenessPercent:1, Speed:1});
      assert.equal(role.basis, 'curated');
    }
    for (const main of ['HealthPercent','DefensePercent']) assert.deepEqual(fits('Necklace',main), []);
    assert.ok(fits('Necklace','AttackPercent').length);
  }
  assert.equal(profileIds.size, 3);
  const observed = extra.find(p => p.heroId === 'c5033' && p.evidence.catalogOnly);
  assert.ok(observed, 'Coli should also display public observations separately');
  assert.ok(roles.heroes.find(h => h.id === 'c5033').builds.some(b => b.name === observed.buildName));
  for (const set of observed.sets) {
    const fits = roles.forItem(exampleItem(set,'Helmet','Health')).filter(r => r.heroId === 'c5033');
    assert.ok(fits.every(r => profileIds.has(r.profileId)), set);
  }
});

test('every added build has auditable evidence and low-confidence builds cannot qualify as an automatic trial', () => {
  const curatedIds = new Set(curated.map(p => p.heroId));
  const roles = buildRoles(catalog.heroes.map(h => ({code:h.id})));
  const directory = new Map(roles.heroes.map(h => [h.id,h]));
  for (const p of extra) {
    const e = p.evidence;
    if (curatedIds.has(p.heroId)) {
      assert.equal(e.catalogOnly, true, p.heroName + ' should keep its reviewed profiles');
      assert.equal(e.trialEligible, false, p.heroName);
      for (const set of p.sets) {
        const evaluated = roles.forItem(exampleItem(set,'Helmet','Health'));
        assert.ok(!evaluated.some(r => r.heroId === p.heroId && r.basis === e.kind), p.heroName);
      }
    }
    assert.match(e.source, /^https:\/\//, p.heroName);
    assert.match(e.asOf, /^\d{4}-\d{2}-\d{2}$/, p.heroName);
    assert.equal(typeof e.trialEligible, 'boolean');
    const build = directory.get(p.heroId).builds.find(b => b.name === p.buildName);
    assert.equal(build.trialEligible, e.trialEligible);
    if (e.kind === 'skill') {
      assert.ok(e.reason?.trim(), p.heroName);
      assert.equal(e.trialEligible, false, p.heroName);
    } else {
      assert.equal(e.kind, 'observed', p.heroName);
      const source = new URL(e.source);
      if (source.hostname === 'fribbels.github.io')
        assert.equal(source.searchParams.get('hero'), heroById.get(p.heroId).en, p.heroName);
      else assert.ok(source.pathname.includes('/' + p.heroId + '/'), p.heroName);
      if (e.rtaCount > 0 || e.trialEligible) assert.ok(e.matchSource?.includes('/' + p.heroId + '/'), p.heroName);
      assert.ok(e.sampleCount > 0, p.heroName);
      for (const stat of ['atk','def','hp','spd','crit','cdmg','eff','res'])
        assert.ok(Number.isFinite(e.median[stat]), p.heroName + ' ' + stat);
      if (e.trialEligible) {
        assert.ok(e.sampleCount >= 30 && e.rtaCount >= 30, p.heroName);
        assert.ok(e.rtaUseRate >= 0.05 && e.rtaUseRate <= 1, p.heroName);
        assert.equal(e.setPieces.reduce((sum,s) => sum+s.pieces,0), 6, p.heroName);
        assert.ok(p.primaryStats.length >= 2, p.heroName);
      }
    }
  }
});

test('owning a reference-only hero does not displace a valid generic trial on the same piece', t => {
  const temp = fs.mkdtempDisposableSync(path.join(os.tmpdir(), 'egm-catalog-'));
  t.after(() => temp.remove());
  const dir = temp.path;
  const item = {
    ingameId:'101', gear:'Weapon', set:'RageSet', level:85, enhance:0, rank:'Epic',
    main:{type:'Attack',value:500},
    substats:[
      {type:'AttackPercent',value:8,rolls:1}, {type:'CriticalHitChancePercent',value:5,rolls:1},
      {type:'CriticalHitDamagePercent',value:7,rolls:1}, {type:'EffectivenessPercent',value:8,rolls:1}
    ],
    op:[['att',100],['att_rate',0.08],['cri',0.05],['cri_dmg',0.07],['acc',0.08]]
  };
  const heroes = [{code:'m0063',name:'Mighty Scout'}];
  const candidates = buildRoles(heroes).forItem(item);
  assert.ok(candidates.some(role => role.heroId === 'm0063' && role.owned && !role.trialEligible));
  assert.ok(candidates.some(role => role.generic && role.trialEligible));
  const save = (name, data) => {
    const file = path.join(dir, name);
    fs.writeFileSync(file, JSON.stringify(data));
    return file;
  };
  const gearFile = save('gear.json', {items:[item],heroes});
  const context = save('context.json', {
    sourceSha256:createHash('sha256').update(fs.readFileSync(gearFile)).digest('hex'),
    completedIds:[], excluded:{}, outputDir:dir, completionScript:path.join(dir,'status.js')
  });
  const settings = save('settings.json', {targetOther:45,trialPercent:1});
  execFileSync(process.execPath, [require.resolve('../engine/review.cjs'), '--gear', gearFile,
    '--context', context, '--stage', dir, '--settings', settings]);
  const report = JSON.parse(fs.readFileSync(path.join(dir, '장비판정.json'), 'utf8'));
  const [result] = report.items;
  assert.equal(result.qualityDecision, '강화 시험');
  assert.equal(result.fit.generic, true);
  assert.equal(result.fit.trialEligible, true);
  assert.equal(report.heroCatalog.heroes.find(h => h.id === 'm0063').owned, true);
});
