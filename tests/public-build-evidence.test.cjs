'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { activeSets, profilesFor } = require('../tools/make-public-builds.cjs');

const hero = { id: 'c5033', name: '전술형 콜리' };
const medians = { atk: 3510, cdmg: 156, crit: 25, def: 1080, eff: 190, hp: 11500, res: 5, spd: 266 };
const profile = { sets: [{ set: 'acc', pieces: 2 }, { set: 'speed', pieces: 4 }],
  count: 100, median: medians };
function build(p, matches) {
  return profilesFor(hero, { id: hero.id, profiles: [p], rta: matches, fetched: '2026-12-04' });
}
const matchup = { sets: ['speed', 'acc'], count: 100, use_rate: 0.6 };

test('counts actual primary axes and only matching PvP set evidence', () => {
  const [b] = build(profile, [matchup]);
  assert.deepEqual(new Set(b.stats), new Set(['AttackPercent', 'Speed', 'EffectivenessPercent']));
  assert.equal(b.evidence.trialEligible, true);
  assert.equal(build(profile, [{...matchup, sets: ['speed', 'immune']}])[0].evidence.trialEligible, false);
});

test('upload samples, low RTA counts and incomplete sets remain reference only', () => {
  assert.equal(build(profile, [])[0].evidence.trialEligible, false);
  assert.equal(build({...profile, count: 10}, [matchup])[0].evidence.trialEligible, false);
  assert.equal(build(profile, [{...matchup, count: 10}])[0].evidence.trialEligible, false);
  assert.equal(build({...profile, sets: [{set: 'speed', pieces: 4}]},
    [{...matchup, sets: ['speed']}])[0].evidence.trialEligible, false);
});

test('repeated two-piece sets match multiplicity and reject invalid counts', () => {
  assert.deepEqual(activeSets([{set: 'acc', pieces: 4}, {set: 'res', pieces: 2}]),
    {active: ['acc', 'acc', 'res'], total: 6});
  assert.equal(activeSets([{set: 'unknown', pieces: 2}]), null);
  assert.equal(activeSets([{set: 'speed', pieces: 2}]), null);
  assert.equal(activeSets([{set: 'counter', pieces: 4}, {set: 'speed', pieces: 4}]), null);
});
