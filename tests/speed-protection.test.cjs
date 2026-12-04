'use strict';

const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const {createHash} = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');

const types = {speed:'Speed', max_hp:'Health', acc:'EffectivenessPercent', res:'EffectResistancePercent'};

function weapon(id, initialSpeed, hits = [], overrides = {}) {
  const base = [['speed', initialSpeed], ['max_hp', 155], ['res', .04]];
  if (overrides.rank !== 'Heroic') base.push(['acc', .04]);
  const op = [['att', 100], ...base, ...hits];
  const substats = [];
  for (const [key, delta] of op.slice(1)) {
    let line = substats.find(x => x.type === types[key]);
    if (!line) { line = {type:types[key], value:0, rolls:0}; substats.push(line); }
    line.value += key === 'acc' || key === 'res' ? Math.round(delta * 100) : delta;
    line.rolls++;
  }
  return {ingameId:id, gear:'Weapon', set:'HitSet', rank:'Epic', level:85, enhance:hits.length * 3,
    code:'ecw6w', main:{type:'Attack', value:500}, substats, op, ...overrides};
}

test('a reachable 20 and all speed-main boots stay outside executable cleanup records', t => {
  const folder = fs.mkdtempDisposableSync(path.join(os.tmpdir(), 'gear-speed-protection-'));
  t.after(() => folder.remove());
  const health = ['max_hp', 155], speed3 = ['speed', 3], speed4 = ['speed', 4];
  const boots = weapon(7, 2);
  boots.gear = 'Boots';
  boots.main = {type:'Speed', value:40};
  boots.op[0] = ['speed', 8];
  boots.op[1] = ['att_rate', .04];
  boots.substats[0] = {type:'AttackPercent', value:4, rolls:1};
  const items = [
    weapon(1, 2, [speed3, speed3, health]),                        // 8 + 2*4 + 4 = 20
    weapon(2, 4, [health, health]),                               // 4 + 3*4 + 3 = 19
    weapon(3, 5, [health, health]),                               // already rolled 5; future rolls still capped at +4
    weapon(4, 2, [speed3, speed3, health], {level:88}),           // no reforge
    weapon(5, 4, [speed4, speed4, health], {rank:'Heroic'}),     // +12 reveals a line
    weapon(6, 3, [], {code:'ecw6w_chaos'}), boots,
    weapon(8, 2, [speed3, speed3, health], {reforgeable:false}),
    weapon(9, 2, [speed3, speed3, health], {set:'LifestealSet', code:'eus6w', name:'Unknown'}),
  ];
  const gear = path.join(folder.path, 'gear.json');
  fs.writeFileSync(gear, JSON.stringify({items, heroes:[]}));
  const context = path.join(folder.path, 'context.json');
  fs.writeFileSync(context, JSON.stringify({
    sourceSha256:createHash('sha256').update(fs.readFileSync(gear)).digest('hex'),
    completedIds:[], excluded:{}, outputDir:folder.path, completionScript:path.join(folder.path, 'status.js'),
  }));
  execFileSync(process.execPath, [path.join(__dirname, '../engine/review.cjs'), '--gear', gear, '--stage', folder.path, '--context', context]);
  const report = JSON.parse(fs.readFileSync(path.join(folder.path, '장비판정.json'), 'utf8'));
  const byId = new Map(report.items.map(x => [Number(x.id), x]));
  const sales = new Set(report.records.map(x => Number(x.id)));
  for (const [id, ceiling, protectedFlag] of [
    [1,20,true], [2,19,false], [3,20,true], [4,16,false], [5,19,false],
    [6,27,true], [7,null,true], [8,16,false], [9,16,true],
  ]) {
    const row = byId.get(id);
    assert.equal(row.speedCeiling, ceiling, 'speed ceiling, id '+id);
    assert.equal(row.speedProtected, protectedFlag, 'speed protection, id '+id);
    if (protectedFlag) {
      assert.equal(row.actionable, false);
      assert.equal(sales.has(id), false);
    }
  }
  assert.equal(byId.get(3).flatHits, 2);
  assert.equal(byId.get(6).otherworld, true);
  assert.equal(byId.get(9).conditionalSpeedCeiling, 20);
  assert.ok(sales.has(2), 'nonprotected two-flat-hit control');
});
