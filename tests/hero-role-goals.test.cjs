'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const {findRoleGrades} = require('../engine/hero-role-goals.cjs');

const HP='HealthPercent', DEF='DefensePercent', ATK='AttackPercent', CD='CriticalHitDamagePercent';
const CC='CriticalHitChancePercent', RES='EffectResistancePercent', EFF='EffectivenessPercent', SPD='Speed';
function row(id,slot,set,lines,extra={}) {
  const main={type:{Weapon:'Attack',Armor:'Defense',Helmet:'Health',Necklace:HP,Ring:HP,Boots:SPD}[slot],value:{Weapon:525,Armor:310,Helmet:2835,Necklace:65,Ring:65,Boots:45}[slot]};
  return {id,level:90,enhance:15,rank:'Epic',slot,slotId:slot,set,setId:set,
    flatHits:0,issue:null,completed:false,raw:{main},main,subs:lines.map(([type,value,hits=0])=>({type,value,hits})),...extra};
}
const tank={name:'기사',sets:{ImmunitySet:2},goals:{hp:23000,efr:100}};
function grades(rows,heroes,changes={},flags={}) {
  const items=rows.map(r=>({id:r.id,qualityDecision:'보관',...changes[r.id]}));
  return findRoleGrades({rows},items,{heroes,compareImmunityPeers:true,...flags});
}
test('late-stage grades use verified reforge eligibility and only affordable conversion lines',()=>{
  const armor=row('a','Armor','ImmunitySet',[[HP,18,2],[RES,18,2],[CC,8,1],[EFF,5]],{level:85,reforgeable:true});
  assert.match(grades([armor],{arunka:tank}).get('a').next,/치확.*방어%/);
  assert.equal(grades([{...armor,level:88,reforgeable:false}],{arunka:tank}).size,0);
  const modified={...armor,subs:armor.subs.map(s=>({...s,modified:s.type===HP}))};
  assert.doesNotMatch(grades([modified],{arunka:tank}).get('a').next,/변환/);
  assert.equal(grades([{...armor,issue:'원본 불일치'}],{arunka:tank}).size,0);
});
test('slow mixed immunity helmet needs both retained peers, including if upgrades are optional',()=>{
  const head=(id,lines)=>row(id,'Helmet','ImmunitySet',lines);
  const mixed=head('mixed',[[ATK,13,1],[DEF,23,2],[EFF,20,2],[SPD,2]]);
  const specialist=head('a',[[DEF,20,2],[EFF,30,3],[RES,8],[SPD,6]]);
  const bulky=head('b',[[HP,22,3],[DEF,8],[EFF,24,2],[SPD,10]]);
  const changes={mixed:{role:'고속 적중형'},a:{conversion:{changesQuality:false}}};
  assert.equal(grades([mixed,specialist,bulky],{arunka:tank},changes).get('mixed').quality,'정리 추천');
  assert.equal(grades([mixed,specialist],{arunka:tank},changes).has('mixed'),false);
  assert.equal(grades([mixed,{...specialist,completed:true},bulky],{arunka:tank},changes).has('mixed'),false);
  assert.equal(grades([mixed,specialist,bulky],{arunka:tank},{...changes,a:{conversion:{changesQuality:true}}}).has('mixed'),false);
  assert.equal(grades([{...mixed,locked:true},specialist,bulky],{arunka:tank},changes).has('mixed'),false);
  assert.equal(grades([mixed,specialist,bulky],{arunka:tank},{...changes,mixed:{role:'다른 PVP 역할'}}).has('mixed'),false);
});
function ringBuild(){
  const slots=['Weapon','Helmet','Armor','Necklace','Boots'];
  const pieces=slots.map((slot,index)=>row('part'+index,slot,index<3?'DestructionSet':'ImmunitySet',
    slot==='Weapon'?[[CC,21],[CD,12],[SPD,7],[ATK,14]]:[[RES,6],[slot==='Necklace'?EFF:HP,12],[CC,10],[CD,11]]));
  const ring=row('candidate','Ring','DestructionSet',[[SPD,3],[CC,13,2],[ATK,6],[CD,6]],{level:85,reforgeable:true,otherworld:true,enhance:6});
  const hero={name:'창공의 일리나브',sets:{DestructionSet:4,ImmunitySet:2},goals:{hp:18000,def:1130,chc:100,chd:225,spd:145},
    base:{atk:800,hp:7000,def:750,spd:95,chc:15,chd:150,eff:0,efr:0},bonus:{HealthPercent:12},supportIds:pieces.map(x=>x.id)};
  return {pieces,ring,hero};
}
test('a ring trial cites five real pieces, all goals, stage and a legally affordable gem',()=>{
  const {pieces,ring,hero}=ringBuild();
  const advice=grades([...pieces,ring],{ilynav:hero}).get(ring.id);
  assert.equal(advice.quality,'강화 시험');
  assert.equal(new Set(advice.caseStudy.otherItemIds).size,5);
  assert.match(advice.next,/\+9/);
  for (const [key,value] of Object.entries(hero.goals)) assert.ok(advice.caseStudy.stats[key]>=value);
  assert.equal(advice.caseStudy.gem.new,DEF);
  assert.ok([ATK,CD].includes(advice.caseStudy.gem.old));
  assert.equal(grades([...pieces,{...ring,issue:'롤 수 불일치'}],{ilynav:hero}).size,0);
  assert.equal(grades([...pieces,ring],{ilynav:{...hero,goals:{...hero.goals,hp:50000}}}).size,0);
  assert.equal(grades([...pieces,ring],{ilynav:{...hero,sets:{DestructionSet:4,HealthSet:2}}}).size,0);
  assert.equal(grades([...pieces,ring],{ilynav:{...hero,sets:{...hero.sets,HealthSet:2}}}).size,0);
  assert.equal(grades([...pieces,ring],{ilynav:hero},{[pieces[0].id]:{qualityDecision:'정리 추천'}}).size,0);
});
test('one lost support can be replaced by another current good item of the required slot and set',()=>{
  const {pieces,ring,hero}=ringBuild();
  const rest=pieces.slice(1);
  assert.equal(grades([...rest,ring],{ilynav:hero}).size,0);
  assert.equal(grades([...rest,ring,{...pieces[0],id:'wrong',setId:'HealthSet'}],{ilynav:hero}).size,0);
  const replacement={...pieces[0],id:'new'};
  assert.ok(grades([...rest,ring,replacement],{ilynav:hero}).get(ring.id).caseStudy.otherItemIds.includes('new'));
});
test('multiple stale hints and a wrong-set hint fall back to five different verified pieces',()=>{
  const {pieces,ring,hero}=ringBuild();
  const fresh=pieces.map((p,i)=>({...p,id:'fresh'+i}));
  const wrong={...pieces[0],setId:'HealthSet'};
  const finished={...pieces[2],completed:true};
  const invalid={...pieces[4],issue:'옵션 오류'};
  const changes={old:{qualityDecision:'정리 추천'}};
  const advice=grades([wrong,finished,invalid,...fresh,ring],{ilynav:hero},changes).get(ring.id);
  assert.deepEqual([...advice.caseStudy.otherItemIds].sort(),fresh.map(p=>p.id).sort());
  const blocked=Object.fromEntries(fresh.filter(p=>p.slotId==='Armor').map(p=>[p.id,{qualityDecision:'정리 추천'}]));
  assert.equal(grades([wrong,finished,invalid,...fresh,ring],{ilynav:hero},blocked).size,0);
  assert.equal(grades([...fresh,ring],{ilynav:{...hero,supportIds:[]}}).get(ring.id).quality,'강화 시험');
});
test('when all five hints exist but miss a new goal, find gear with gains on the requested axes',()=>{
  const {pieces,ring,hero}=ringBuild();
  const improved=row('effect','Helmet','DestructionSet',[[RES,25],[EFF,25],[CC,15],[CD,14]]);
  const changed={...hero,goals:{...hero.goals,eff:35,efr:43,atk:1300}};
  const advice=grades([...pieces,improved,ring],{ilynav:changed}).get(ring.id);
  assert.ok(advice.caseStudy.otherItemIds.includes('effect'));
  assert.ok(advice.caseStudy.stats.eff>=35 && advice.caseStudy.stats.efr>=43 && advice.caseStudy.stats.atk>=1300);
  assert.equal(grades([...pieces,improved,ring],{ilynav:{...changed,goals:{...changed.goals,eff:160}}}).size,0);
});
test('existing finished ring marks investment optional with live ownership and material evidence',()=>{
  const {pieces,ring,hero}=ringBuild();
  pieces[0]={...pieces[0],equipped:'다른 영웅'};
  const finished=row('ready','Ring','DestructionSet',[[SPD,4],[CC,24,3],[DEF,12,1],[CD,10,1]],{equipped:'기존 장착자'});
  const advice=grades([...pieces,ring,finished],{ilynav:hero}).get(ring.id);
  assert.equal(advice.caseStudy.finishedAlternative.id,'ready');
  assert.equal(advice.caseStudy.finishedAlternative.equipped.length,2);
  assert.match(advice.reason,/추가 강화·재련·변환 없이/);
  assert.match(advice.next,/ready.*대안.*\+9/);
  assert.equal(grades([...pieces,ring,{...finished,completed:true}],{ilynav:hero}).get(ring.id).caseStudy.finishedAlternative,undefined);
  const reforgeable={...finished,level:85,reforgeable:true};
  const other=grades([...pieces,ring,reforgeable],{ilynav:hero}).get(ring.id);
  assert.equal(other.caseStudy.finishedAlternative.reforge,true);
  assert.match(other.reason,/반지 90 재련 후/);
});
test('partial Ras route preserves the existing scarcity and checkpoint verdict',()=>{
  const weapon=row('w','Weapon','FervorSet',[[HP,6],[CC,4],[CD,7],[ATK,5]],{enhance:0});
  const heroes={ras:{name:'기원의 라스',goals:{hp:24000,chc:100,chd:280},sets:{FervorSet:2,DestructionSet:4}}};
  const changes={w:{qualityDecision:'강화 시험',reason:'유효 3줄',next:'+3 생명·치확·치피 확인'}};
  assert.equal(grades([weapon],heroes,changes).get('w').next,changes.w.next);
  assert.equal(grades([weapon],heroes,{w:{qualityDecision:'정리 추천'}}).size,0);
  assert.equal(grades([weapon],{}).size,0);
});
