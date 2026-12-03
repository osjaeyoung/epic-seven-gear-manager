'use strict';

const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const {createHash} = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');

const type = {cri:'CriticalHitChancePercent', att_rate:'AttackPercent', max_hp_rate:'HealthPercent',
  cri_dmg:'CriticalHitDamagePercent', res:'EffectResistancePercent'};
const start = {cri:3, att_rate:4, max_hp_rate:5, cri_dmg:7};
const ras = {code:'c2001', name:'기원의 라스'};

function weapon(id, hits = [], initial = start) {
  const lines = new Map();
  const op = [['att', 100]];
  for (const [stat, value] of [...Object.entries(initial), ...hits]) {
    const line = lines.get(stat) ?? {type:type[stat], value:0, rolls:0};
    line.value += value;
    line.rolls++;
    lines.set(stat, line);
    op.push([stat, value / 100]);
  }
  return {ingameId:id, gear:'Weapon', set:'FervorSet', rank:'Epic', level:85, enhance:hits.length*3,
    main:{type:'Attack', value:500}, substats:[...lines.values()], op};
}

function report(t, items, heroes = [ras], settings = {}) {
  const temp = fs.mkdtempDisposableSync(path.join(os.tmpdir(), 'gear-fervor-test-'));
  t.after(() => temp.remove());
  const save = (name, data) => {
    const file = path.join(temp.path, name);
    fs.writeFileSync(file, JSON.stringify(data), 'utf8');
    return file;
  };
  const gear = save('gear.json', {items, heroes});
  const context = save('context.json', {
    sourceSha256:createHash('sha256').update(fs.readFileSync(gear)).digest('hex'),
    completedIds:[], excluded:{}, outputDir:temp.path, completionScript:path.join(temp.path, 'status.js')
  });
  execFileSync(process.execPath, [path.join(__dirname, '../engine/review.cjs'), '--gear', gear,
    '--stage', temp.path, '--context', context, '--settings', save('settings.json', settings)]);
  return JSON.parse(fs.readFileSync(path.join(temp.path, '장비판정.json'), 'utf8'));
}

test('reported +0 weapon and useful +3/+6 rolls get one checkpoint, outside the sale list', t => {
  const hp = ['max_hp_rate', 4], cd = ['cri_dmg', 4], atk = ['att_rate', 4];
  const twoLinePeer = weapon(8,[hp,hp,hp,hp,hp],{cri:3,att_rate:4,max_hp_rate:5,res:4});
  const weakThreeLinePeer = weapon(9,[atk,atk,atk,atk,atk]);
  const items = [weapon(148623616), weapon(2,[hp]), weapon(3,[hp,cd]), weapon(4,[atk]),
    weapon(5,[hp,atk]), weapon(6,[hp,cd,hp]), weapon(7,[],{cri:3,att_rate:4,max_hp_rate:5,res:4}),
    twoLinePeer, weakThreeLinePeer];
  const result = report(t, items);
  const byId = new Map(result.items.map(item => [item.id, item]));
  for (const [id, next] of [['148623616',3], ['2',6], ['3',9]]) {
    const item = byId.get(id);
    assert.equal(item.decision, '강화 시험');
    assert.match(item.fit.trialBasis, /혼신/);
    assert.ok(item.next.includes('+' + next), item.next);
    assert.equal(item.actionable, false);
    assert.ok(!result.records.some(candidate => candidate.id === id));
  }
  assert.equal(byId.get('148623616').fit.trialDirectionFraction, 0);
  for (const id of ['4', '5', '6', '7']) assert.doesNotMatch(byId.get(id).fit?.trialBasis ?? '', /혼신/);
  assert.equal(byId.get('4').decision, '정리 추천');
});

test('a usable finished substitute, a stricter line requirement, or missing Ras disables the exception', t => {
  const item = weapon(101);
  const goodPeer = weapon(102,[['max_hp_rate',8], ['cri',4], ['cri_dmg',7], ['max_hp_rate',7], ['cri',5]]);
  for (const result of [report(t,[item,goodPeer]), report(t,[item],[ras],{minUseful:4}), report(t,[item],[])]) {
    const entry = result.items.find(row => row.id === '101');
    assert.doesNotMatch(entry.fit?.trialBasis ?? '', /혼신/);
    assert.equal(entry.actionable, true);
  }
});
