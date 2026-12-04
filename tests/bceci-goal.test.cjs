'use strict';

const assert = require('node:assert/strict');
const test = require('node:test');
const {findCeciliaTrials} = require('../engine/bceci-goal.cjs');

function sub(type,value,rolls=1) {
  return {type,value,rolls,hits:rolls-1,verified:true,modified:false};
}

function item(id,slot,set,level,main,value,subs) {
  return {id, slotId:slot, setId:set, level, rank:'Epic', enhance:15, flatHits:0,
    main:{type:main,exportedValue:value}, subs, reforgeable:level===85, raw:{reforgeable:true}};
}

function support() {
  return [
    item('a','Weapon','ImmunitySet',90,'Attack',525,[sub('HealthPercent',31),sub('Speed',3)]),
    item('b','Helmet','HitSet',90,'Health',2835,[sub('HealthPercent',35),sub('Defense',39),sub('Speed',9)]),
    item('c','Armor','PursuitSet',90,'Defense',310,[sub('HealthPercent',22),sub('DefensePercent',19),sub('Speed',7)]),
    item('d','Necklace','PursuitSet',88,'HealthPercent',65,[sub('DefensePercent',22),sub('Speed',17)]),
    item('e','Boots','CounterSet',85,'HealthPercent',60,[sub('DefensePercent',6),sub('Speed',12,4)]),
  ];
}

function ring(hits=[]) {
  const lines = {max_hp_rate:sub('HealthPercent',6), def:sub('Defense',32),
    cri:sub('CriticalHitChancePercent',4), def_rate:sub('DefensePercent',5)};
  const start = [['max_hp',540],['max_hp_rate',.06],['def',32],['cri',.04],['def_rate',.05]];
  const row = item('trial','Ring','ImmunitySet',85,'Health',2700,Object.values(lines));
  row.enhance = hits.length*3;
  for (const [key,amount] of hits) {
    const s = lines[key];
    s.value+=amount;
    s.rolls++;
    s.hits++;
    start.push([key,key==='def'?amount:amount/100]);
  }
  row.flatHits = lines.def.hits;
  row.raw.op = start;
  return row;
}

function run(r,parts=support(),config={},extraGrades=[]) {
  const rows = [...parts,r];
  const items = [...rows.map(x=>({id:x.id,qualityDecision:'보관'})),...extraGrades];
  return findCeciliaTrials({rows},items,config).get(r.id);
}

test('checks profile SSS, both set bonuses, real five items and actual reforge sums',()=>{
  const result = run(ring());
  assert.equal(result.quality,'강화 시험');
  assert.deepEqual(result.caseStudy.stats,{hp:28056,def:1583,spd:151});
  assert.deepEqual(result.caseStudy.reforgeIds,['e','trial']);
  assert.equal(result.caseStudy.requiredHPPercent,32);
  assert.equal(result.caseStudy.requiredBeforeReforge,27);
  assert.equal(result.caseStudy.assumedAdditionalHPHits,3);
});

test('updates +3/+6/+9 outcomes from actual rolls and removes routes after two flat hits',()=>{
  const h=['max_hp_rate',7], l=['max_hp_rate',4], d=['def_rate',7], c=['cri',3], flat=['def',30];
  assert.equal(run(ring([h])).caseStudy.assumedAdditionalHPHits,2);
  assert.ok(run(ring([d])));
  assert.equal(run(ring([c])),undefined);
  assert.equal(run(ring([flat])),undefined);
  assert.ok(run(ring([d,h])));
  assert.equal(run(ring([d,d])),undefined);
  assert.ok(run(ring([h,c,h])));
  assert.equal(run(ring([h,c,l])),undefined);
  assert.equal(run(ring([h,h,flat,flat])),undefined);
  assert.equal(run(ring([h,h,h,c,c])).quality,'보관');
});

test('snapshot changes, a rejected part, set changes and a newly owned finished ring affect the trial',()=>{
  const parts=support(), trial=ring();
  const config={supportIds:parts.map(p=>p.id)};
  assert.equal(run(trial,parts,{...config,hp:29000}),undefined);
  assert.equal(run(trial,parts,{...config,reservedIds:['a']}),undefined);
  assert.equal(run(trial,parts,config,[{id:'e',qualityDecision:'정리 추천'}]),undefined);
  assert.equal(run(trial,parts.map(p=>p.id==='c'?{...p,setId:'HitSet'}:p),config),undefined);
  const replacement={...parts[0],id:'new-id'};
  assert.ok(run(trial,[replacement,...parts.slice(1)],config).caseStudy.supportIds.includes('new-id'));
  const complete=item('good','Ring','ImmunitySet',90,'Health',2835,[sub('HealthPercent',35),sub('DefensePercent',10)]);
  assert.equal(run(trial,[...parts,complete],config),undefined);
  const noReforge=parts.map(p=>p.id==='e'?{...p,level:88,reforgeable:true}:p);
  assert.equal(run(trial,noReforge,config),undefined);
  assert.equal(run(trial,parts,{def:1750}),undefined);
});

test('a flat-main immunity helmet uses a real ring and changes grade only when its target is practical',()=>{
  const parts=support().filter(p=>p.slotId!=='Helmet');
  parts.push(item('r','Ring','WarfareSet',90,'HealthPercent',65,
    [sub('DefensePercent',26),sub('Health',259),sub('Speed',16)]));
  const head=ring();
  head.slotId='Helmet';
  head.subs[0].value=7;
  const disposal=[{id:head.id,decision:'정리 추천',qualityDecision:'정리 추천'}];
  const initial=run(head,parts,{},disposal);
  assert.equal(initial.quality,'정리 추천');
  assert.equal(initial.caseStudy.requiredHPPercent,44);
  assert.equal(initial.caseStudy.minimumAdditionalHPHits,4);
  assert.equal(initial.caseStudy.minimumTotalGainAtThoseHits,30);
  assert.equal(run(head,parts),undefined);
  assert.equal(run(head,parts,{},[{id:head.id,qualityDecision:'정리 추천',decision:'속도 보호'}]),undefined);
  assert.equal(run(head,parts,{reservedIds:['r']},disposal),undefined);

  // Both improvements in the next export are needed for a three-hit route.
  const stronger={...parts.at(-1),id:'new-ring',subs:[sub('DefensePercent',26),sub('Health',400,2),sub('Speed',16)]};
  const newWeapon={...parts[0],id:'new-weapon',subs:[sub('HealthPercent',41,5),sub('Speed',3)]};
  const changed=[...parts,stronger,newWeapon];
  const upgraded=run(head,changed,{},disposal);
  assert.equal(upgraded.quality,'강화 시험');
  assert.ok(upgraded.caseStudy.supportIds.includes('new-ring'));
  assert.equal(run(head,changed,{},[{id:head.id,decision:'보관',qualityDecision:'보관'}]),undefined);
});
