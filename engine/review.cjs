'use strict';
const fs = require('node:fs');
const path = require('node:path');
const {parseArgs} = require('node:util');
const {loadSnapshot, reveals} = require('./source.cjs');
const {buildRoles} = require('./roles.cjs');
const {render} = require('./render_independent.cjs');
const {applyPersonalGoals} = require('./personal-grade.cjs');
const gemRanges = require('./mod-gems.json');

const SP='Speed', CC='CriticalHitChancePercent', CD='CriticalHitDamagePercent';
const AP='AttackPercent', HP='HealthPercent', DP='DefensePercent', EF='EffectivenessPercent', ER='EffectResistancePercent';
const labels = {[AP]:'공격력', [HP]:'생명력', [DP]:'방어력', [EF]:'효과적중', [ER]:'효과저항',
  [CC]:'치확', [CD]:'치피', [SP]:'속도', Attack:'깡공', Defense:'깡방', Health:'깡생'};
const flats=new Set(['Health','Defense','Attack']);
const factor=t=>t===SP?2:t===CC?1.6:t===CD?8/7:flats.has(t)?0:1;
const pct=t=>t.endsWith('Percent')?'%':'';
const round=n=>Math.round(n*10)/10;
const speedBonus=[0,1,2,3,4,4], cdBonus=[1,2,3,4,6,7], pctBonus=[1,3,4,5,7,8];
const focusGoal={[AP]:33,[DP]:33,[HP]:33,[EF]:33,[ER]:33,[CC]:22,[CD]:29};
const focusMid={[AP]:19,[DP]:19,[HP]:19,[EF]:19,[ER]:19,[CC]:12,[CD]:16};
const defaultSettings=Object.freeze({targetHit:75,targetCrit:80,targetOther:70,minUseful:3,trialPercent:25,allowConcentration:true});
function loadSettings(file) {
  if (file===undefined) return defaultSettings;
  const overrides=JSON.parse(fs.readFileSync(file,'utf8').replace(/^\uFEFF/,''));
  if (!overrides || Array.isArray(overrides) || typeof overrides!=='object') throw Error('판정설정은 JSON 객체여야 합니다.');
  const ranges={targetHit:[0,150],targetCrit:[0,150],targetOther:[0,150],minUseful:[1,4],trialPercent:[1,100]};
  for(const [key,value] of Object.entries(overrides)) {
    if (!Object.hasOwn(defaultSettings,key)) throw Error('지원하지 않는 독립 판정 옵션: '+key);
    if (key==='allowConcentration') {
      if (typeof value!=='boolean') throw Error(key+'에는 true 또는 false를 입력하세요.');
    } else {
      const [min,max]=ranges[key];
      if (!Number.isInteger(value)||value<min||value>max) throw Error(key+' 범위: '+min+'~'+max+' 정수');
    }
  }
  return Object.freeze({...defaultSettings,...overrides});
}
const policy=row=>row.settings||defaultSettings;
function reforge(t,h,can) {
  if(!can || flats.has(t) || t==='unseen') return 0;
  const k=Math.min(5,h);
  return t===SP?speedBonus[k]:t===CC?k+1:t===CD?cdBonus[k]:pctBonus[k];
}
function midpoint(row,t) {
  const enhanced=row.otherworld||row.raw.level===88;
  if(t===SP)return 3;
  if(t===CC)return enhanced?4.5:4;
  if(t===CD)return enhanced?6.5:5.5;
  return enhanced?7.5:6;
}
function typical(row,t) { return Math.floor(midpoint(row,t)+0.5); }
function amount(t,v) {return labels[t]+' '+v+pct(t);}
function goal(row) {
  const p=policy(row);
  return row.raw.set==='HitSet'?p.targetHit:row.raw.set==='CriticalSet'?p.targetCrit:p.targetOther;
}
const order=['Weapon','Armor','Helmet','Necklace','Ring','Boots'];

// Distribution of future target lines, grouped by the number of hits per line.
// A Heroic +12 reveal is not an upgrade on one of the three existing lines.
const pathCache=new Map();
function paths(stage,rank,numLines) {
  const key=[stage,rank,numLines].join('/');
  if(pathCache.has(key))return pathCache.get(key);
  let states=new Map([['0,0,0,0',1]]);
  let count=numLines;
  for(let step=stage+3;step<=15;step+=3) {
    if(reveals[rank].includes(step) && count<4) {count++;continue;}
    const next=new Map();
    for(const [key,p] of states) for(let i=0;i<count;i++) {
      const hits=key.split(',').map(Number);hits[i]++;
      const k=hits.join(',');next.set(k,(next.get(k)||0)+p/count);
    }
    states=next;
  }
  const result=[...states].map(([k,p])=>[k.split(',').map(Number),p]);
  pathCache.set(key,result); return result;
}
function signature(row) {const a=row.raw;return [a.gear,a.set,a.main.type].join('|');}
function score(parts) {return parts.reduce((sum,v)=>sum+v,0);}
function calcSpec(row,role,stats) {
  const a=row.raw;
  const weights=stats.map(s=>(role.w[s.type]||0)*factor(s.type));
  const w=role.w;
  const core=stats.filter(s=>!flats.has(s.type)&&w[s.type]>=0.9);
  const useful=stats.filter(s=>!flats.has(s.type)&&w[s.type]>=0.55);
  const legal=Object.keys(w).filter(t=>w[t]>=0.55 && !flats.has(t) && t!==a.main.type &&
    !(a.gear==='Armor'&&t===AP) && !(a.gear==='Weapon'&&t===DP)).length;
  // A weapon cannot have DEF%, and an armor cannot have ATK%. Leave the
  // three-line gate intact, but give a small allowance on the numerical target.
  const slotAllowance=Math.min(1.12,1+0.05*Math.max(0,Math.min(4,Object.keys(w).filter(t=>w[t]>=0.55&&!flats.has(t)).length)-legal));
  const base=score(stats.map((s,i)=>weights[i]*s.value))*slotAllowance;
  const ref=score(stats.map((s,i)=>weights[i]*(s.value+reforge(s.type,s.h,row.reforgeable))))*slotAllowance;
  const focusIndices=stats.map((s,i)=>focusGoal[s.type] && role.focusTypes.includes(s.type) &&
    w[s.type]>=0.9 && !s.modified && s.h>=2 && s.value>=focusMid[s.type]?i:-1).filter(i=>i>=0);
  const focusIndex=focusIndices[0]??-1;
  return {role, weights, base,ref,slotAllowance,useful,core,focusIndex,focusIndices};
}
function gemOptions(row,natural,stats,stage) {
  const minUseful=stage===15?3:policy(row).minUseful;
  if(row.issue || flatTotal(stats)>=2 || natural.useful.length<Math.min(2,minUseful))return [];
  const role=natural.role;
  const claimed=row.plannedFor||row.equipped;
  if(claimed && !role.name.startsWith(claimed+' · '))return [];
  const tier=row.reforgeable || row.raw.level===90?'reforged':'unreforged';
  const taken=new Set([row.raw.main.type,...stats.map(x=>x.type)]);
  const previous=stats.findIndex(s=>s.modified);
  const targets=Object.keys(role.w).filter(t=>role.w[t]>=0.9 && !flats.has(t) && !taken.has(t) &&
    !(row.raw.gear==='Armor'&&t===AP) && !(row.raw.gear==='Weapon'&&t===DP));
  const out=[];
  for(const [i,source] of stats.entries()) {
    if(source.h>1 || previous>=0&&previous!==i || role.w[source.type]>=0.9 || source.type===SP&&row.speedProtected)continue;
    for(const t of targets) {
      const range=gemRanges[tier][t];
      // Reforge bonuses on other lines remain in calcSpec. The selected gem
      // table already includes the reforge increment on the replacement line.
      const [low,high]=range[source.h];
      const virtual=stats.slice();
      virtual[i]={type:t,value:low-reforge(t,source.h,row.reforgeable),h:source.h,modified:true};
      const spec=calcSpec(row,role,virtual);
      if(spec.ref<=natural.ref+1e-8 || spec.useful.length<minUseful && !(spec.focusIndex>=0 && (stage===15 || policy(row).allowConcentration)))continue;
      out.push({...spec,natural,virtual,gem:{i,t,source,low,high,range,tier}});
    }
  }
  return out;
}
// Ordinary 85 Epic rolls. Exclude +5 speed and condition the model on +2..4.
// Flat stats have zero role weight; their number of hits is still checked separately.
function roll85(t) {
  if(flats.has(t))return [0];
  if(t===SP)return [2,3,4];
  if(t===CC)return [3,4,5];
  if(t===CD)return [4,5,6,7];
  return [4,5,6,7,8];
}
const rollSumCache=new Map();
function rollSums85(t,n) {
  const key=t+'/'+n;
  if(rollSumCache.has(key))return rollSumCache.get(key);
  const steps=roll85(t);
  let sums=new Map([[0,1]]);
  for(let k=0;k<n;k++) {
    const next=new Map();
    for(const [sum,p] of sums)for(const step of steps)next.set(sum+step,(next.get(sum+step)||0)+p/steps.length);
    sums=next;
  }
  rollSumCache.set(key,sums);
  return sums;
}
function sizedFocusRolls(row,spec) {
  return row.raw.level===85 && row.raw.rank==='Epic' && !row.otherworld && spec.focusIndices.length>0;
}
function focusOutcomes(row,spec,stats,counts,target,normal) {
  let pass=0,focus=0;
  function walk(i,points,hasFocus,p) {
    if(i===stats.length){
      if(hasFocus)focus+=p;
      if(hasFocus || normal && points>=target-1e-8)pass+=p;
      return;
    }
    const stat=stats[i],n=counts[i],hits=stat.h+n,gem=spec.gem;
    if(gem?.i===i) {
      walk(i+1,points+gem.range[hits][0]*spec.weights[i]*spec.slotAllowance,hasFocus,p);
      return;
    }
    const base=stat.value+reforge(stat.type,hits,row.reforgeable);
    for(const [gain,chance] of rollSums85(stat.type,n)){
      const value=base+gain;
      const qualifies=hits>=3 && spec.focusIndices.includes(i) && value>=focusGoal[stat.type];
      walk(i+1,points+value*spec.weights[i]*spec.slotAllowance,hasFocus||qualifies,p*chance);
    }
  }
  walk(0,0,false,1);
  return {pass,focus};
}
function targetProbability(row, spec, stats, stage, lineCount) {
  const remaining=(15-stage)/3, focus=spec.focusIndex;
  const normal=spec.useful.length>=policy(row).minUseful && spec.core.length>=1;
  const focused=policy(row).allowConcentration && focus>=0 && spec.useful.length>=2;
  if(!normal && !focused) return {p:0, focusP:0};
  const target=goal(row)+(spec.role.conditional?4:0);
  const gem=spec.gem;
  const gains=stats.map((s,i)=>Array.from({length:remaining+1},(_,n)=>
    spec.weights[i]*(gem?.i===i?(s.h+n<=1?gem.range[s.h+n][0]:0):
      s.value+n*midpoint(row,s.type)+reforge(s.type,s.h+n,row.reforgeable))*spec.slotAllowance));
  const outcomes=paths(stage,row.raw.rank,lineCount);
  const knownFlat=flatTotal(stats),flatIndexes=stats.map((s,i)=>flats.has(s.type)?i:-1).filter(i=>i>=0);
  let p=0,focusP=0;
  for(const [counts,prob] of outcomes) {
    if(gem && gem.source.h+counts[gem.i]>1)continue;
    if(knownFlat+flatIndexes.reduce((n,i)=>n+counts[i],0)>=2)continue;
    if(focused && sizedFocusRolls(row,spec)) {
      const result=focusOutcomes(row,spec,stats,counts,target,normal);
      p+=prob*result.pass;
      focusP+=prob*result.focus;
      continue;
    }
    let total=score(gains.map((g,i)=>g[counts[i]]));
    if(gem && stats.length===3 && row.raw.rank==='Heroic' && stage<12) {
      // If +12 reveals the intended target, a duplicate gem is illegal. In
      // that case the naturally revealed target and the original line remain.
      const source=gem.source,sourceHits=counts[gem.i],revealHits=counts[3];
      const original=(source.value+sourceHits*midpoint(row,source.type)+reforge(source.type,source.h+sourceHits,row.reforgeable))*spec.natural.weights[gem.i];
      const revealed=((1+revealHits)*midpoint(row,gem.t)+reforge(gem.t,revealHits,row.reforgeable))*spec.weights[gem.i];
      total=Math.min(total,total-gains[gem.i][sourceHits]+(original+revealed)*spec.slotAllowance);
    }
    const win=normal && total>=target-1e-8;
    let hit=false;
    if(focused) {
      hit=spec.focusIndices.some(i=>{const s=stats[i],n=counts[i];return s.h+n>=3 &&
        s.value+n*midpoint(row,s.type)+reforge(s.type,s.h+n,row.reforgeable)>=focusGoal[s.type];});
    }
    if(hit)focusP+=prob;
    if(win||hit)p+=prob;
  }
  return {p,focusP};
}
function statsOf(row) {return row.raw.substats.map(s=>({type:s.type,value:s.value,h:s.rolls-1,modified:!!s.modified}));}
function flatTotal(stats) {return stats.reduce((sum,s)=>sum+(flats.has(s.type)&&!s.modified?s.h:0),0);}
const rasWeaponStats=[HP,CC,CD];
const leftKeepScore=53;
function hasRasWeaponStats(stats) {
  return rasWeaponStats.every(type=>stats.some(stat=>stat.type===type));
}
function needsRasWeaponTrial(row,spec,stats,stage,peers) {
  if(stage>6 || row.raw.set!=='FervorSet' || row.raw.gear!=='Weapon' || row.raw.level!==85 ||
    row.raw.rank!=='Epic' || row.otherworld || spec.gem || spec.role.heroId!=='c2001' || !spec.role.owned ||
    spec.useful.length<policy(row).minUseful || !hasRasWeaponStats(stats)) return false;
  return stats.every(stat=>!stat.modified && (stat.h===0 || rasWeaponStats.includes(stat.type))) &&
    !peers.some(peer=>peer.rasWeaponReplacement);
}
function quality(row,roles,stats,stage,peers,lineCount=stats.length) {
  const complete=stage===15; const flat=flatTotal(stats);
  const settings=policy(row), threshold=settings.trialPercent/100;
  const noSpeed=row.raw.set==='SpeedSet'&&row.raw.main.type!==SP&&!stats.some(s=>s.type===SP);
  const specs=roles.flatMap(r=>{
    const natural=calcSpec(row,r,stats);
    return [natural,...gemOptions(row,natural,stats,stage)];
  });
  const plans=specs.map(s=>{
    const {role}=s;
    const focused=s.focusIndex>=0 && s.useful.length>=2 && (complete||settings.allowConcentration);
    const valid=s.useful.length>=(complete?3:settings.minUseful) || focused;
    const peerScores=peers.get(role.profileId)||[];
    const stronger=peerScores.filter(x=>x.id!==row.id && x.value>=s.ref+4).length;
    const freeAhead=peerScores.filter(x=>x.id!==row.id && x.free && x.value>=s.ref+4).length;
    const coverage=peerScores.filter(x=>x.id!==row.id).length;
    const pInfo=(!complete && valid && !noSpeed && flat<2 && role.trialEligible && (role.owned||role.generic))?
      targetProbability(row,s,stats,stage,lineCount):{p:0,focusP:0};
    const rareConcentration=focused && s.focusIndices.some(i=>stats[i].h>=3 &&
      stats[i].value+reforge(stats[i].type,stats[i].h,row.reforgeable)>=focusGoal[stats[i].type]);
    // For finished pieces the main and set were already validated against the
    // build. A useful pair of large defensive lines can fill a real last slot.
    const right=order.indexOf(row.raw.gear)>=3;
    const actualUser=Boolean(row.equipped && role.name.startsWith(row.equipped+' ·'));
    const twoStrong=right && s.core.filter(x=>x.value*factor(x.type)>=15 && x.h>=1).length>=2 && (!role.conditional||actualUser);
    const high=s.ref>=goal(row)-3 && valid;
    const usable=(role.owned||role.generic) && s.core.length>0 && (s.useful.length>=3 || twoStrong || rareConcentration) &&
      (s.ref>=(right?48:leftKeepScore)+(role.conditional?6:0) || twoStrong&&s.ref>=39) &&
      (freeAhead<3 || high || rareConcentration);
    const speed=stats.find(s=>s.type===SP);
    const speedValue=speed?speed.value+reforge(SP,speed.h,row.reforgeable):0;
    const otherLines=s.useful.filter(s=>s.type!==SP);
    const strongCompanion=otherLines.some(x=>x.value*factor(x.type)>=20 && x.h>=1);
    const speedFit=(role.w[SP]||0)>=0.55 && speedValue>=16 &&
      ((speedValue>=18 && otherLines.some(x=>role.w[x.type]>=0.9) && (otherLines.length>=2 || freeAhead<3)) ||
       (otherLines.length>=2 && s.ref>=49 && freeAhead<3) || (strongCompanion && freeAhead<2));
    const coreCombo=s.core.filter(x=>x.value*factor(x.type)>=7.5).length>=3 && s.ref>=60 && freeAhead<5;
    // An already rolled +12 can be worth keeping without meeting the investment target.
    // Check the same role against real peers at the minimum gain on every possible last line.
    const testFloor=stage===12 && role.trialEligible && sizedFocusRolls(row,s) && !s.gem && (role.owned||role.generic) && !role.conditional &&
      !noSpeed && flat===0 && pInfo.p<threshold-1e-9 && freeAhead<2 && s.useful.length>=3 &&
      s.useful.filter(x=>x.h>0).length>=2 && stats.every(x=>x.h===0 || s.useful.includes(x));
    const keepAtFloor=testFloor && stats.every((stat,i)=>{
      const after=stats.map((x,j)=>j===i?{...x,h:x.h+1,value:x.value+roll85(stat.type)[0]}:x);
      return quality(row,[role],after,15,peers).best?.action==='보관';
    });
    let action='정리 추천', priority=0, rasWeaponTrial=false;
    if(flat<2 && complete && (usable || rareConcentration || high || (role.owned||role.generic)&&(speedFit||coreCombo))) {
      action=(role.owned||role.generic)?'보관':'미보유 영웅용 보관';priority=(role.owned||role.generic)?4:3;
    } else if(!complete && pInfo.p>=threshold-1e-9 && (stronger<4||pInfo.p>=0.5-1e-9||focused)) {
      action='강화 시험';priority=5;
    } else if(needsRasWeaponTrial(row,s,stats,stage,peerScores)) {
      action='강화 시험';priority=5;rasWeaponTrial=true;
    } else if(keepAtFloor) {
      action='보관';priority=4;
    } else if(!complete && role.trialEligible && !(role.owned||role.generic) && !noSpeed && flat<2 && valid && (s.ref>=goal(row)-8||rareConcentration)) {
      action='미보유 영웅용 보관';priority=3;
    }
    // Tie-break by quality of the actual match first; use the account priority
    // as a small preference, not a substitute for compatible stats.
    const merit=s.ref+(role.priority||0)*2+((role.owned||role.generic)?2:0)-(role.conditional?5:0)+(actualUser?3:0)+
      (priority===5?pInfo.p*24:0) + (stronger===0?1:0);
    return {s,priority,action,p:pInfo.p,focusP:pInfo.focusP,rareConcentration,speedFit,keepAtFloor,rasWeaponTrial,stronger,freeAhead,coverage,merit};
  });
  plans.sort((a,b)=>b.priority-a.priority||b.merit-a.merit);
  const natural=plans.find(p=>!p.s.gem)||null;
  const conversion=plans.find(p=>p.s.gem && p.priority>0 && (p.priority>(natural?.priority||0) ||
    (complete && p.priority===natural?.priority && p.s.role.heroId===natural?.s.role.heroId &&
      p.s.ref-p.s.natural.ref>=4 && p.merit>natural.merit)));
  return {best:conversion||natural,natural,noSpeed,flat};
}
function makePeerIndex(rows,byItem) {
  const all=new Map();
  for(const r of rows) {
    if(r.raw.enhance!==15||r.completed||r.issue)continue;
    const key=signature(r);if(!all.has(key))all.set(key,new Map());
    const bucket=all.get(key);
    const stats=statsOf(r);
    for(const role of byItem.get(r.id)) {
      if(!bucket.has(role.profileId))bucket.set(role.profileId,[]);
      const value=calcSpec(r,role,stats).ref;
      const rasWeaponReplacement=role.heroId==='c2001' && r.raw.set==='FervorSet' && r.raw.gear==='Weapon' &&
        value>=leftKeepScore && flatTotal(stats)<2 && hasRasWeaponStats(stats);
      bucket.get(role.profileId).push({id:r.id,free:!r.equipped&&!r.plannedFor&&!r.locked&&!r.storage,value,rasWeaponReplacement});
    }
  }
  return all;
}
function branchGuide(row,roles,stats,stage,peers,currentSpec) {
  const currentRole=currentSpec.role;
  const next=stage+3;
  if(reveals[row.raw.rank].includes(next)&&stats.length<4) {
    const legal=[AP,HP,DP,CC,CD,SP,EF,ER,'Attack','Health','Defense'].filter(t=>!stats.some(s=>s.type===t)&&
      t!==row.raw.main.type && !(row.raw.gear==='Armor'&&(t===AP||t==='Attack')) && !(row.raw.gear==='Weapon'&&(t===DP||t==='Defense')));
    const pass=legal.filter(t=>quality(row,roles,[...stats,{type:t,value:typical(row,t),h:0,modified:false}],next,peers).best?.priority>=3);
    return '+'+next+' 새 부옵 기준. '+(pass.length?pass.map(t=>labels[t]).join(' / ')+' 공개 시 계속 평가. 나머지는 역할 투자 중단.':'이 역할로 이어지는 대표 공개 옵션 없음.')+(row.speedProtected?' 속도 보호 별도.':'');
  }
  const pass=[],park=[],fail=[];
  const useRange=policy(row).allowConcentration && sizedFocusRolls(row,currentSpec);
  for(let i=0;i<stats.length;i++) {
    const t=stats[i].type;
    const gains=useRange&&!flats.has(t)?roll85(t):[typical(row,t)];
    const groups=[];
    for(const inc of gains) {
      const after=stats.map((s,j)=>j===i?{...s,value:s.value+inc,h:s.h+1}:s);
      const {best,natural}=quality(row,roles,after,next,peers);
      const keep=!!best && best.priority>=3;
      const hold=!!best?.keepAtFloor;
      const conditions=[];
      if(keep && best.s.role.heroId!==currentRole.heroId)conditions.push(best.s.role.name.split(' · ')[0]+'용');
      if(keep && best.s.gem && (natural?.priority||0)<best.priority){
        conditions.push(labels[best.s.gem.source.type]+'→'+labels[best.s.gem.t]+' 변환 전제');
      }
      const note=conditions.length?' ('+conditions.join(', ')+')':'';
      const prev=groups.at(-1);
      if(prev && prev.keep===keep && prev.hold===hold && prev.note===note)prev.hi=inc;
      else groups.push({lo:inc,hi:inc,keep,hold,note});
    }
    for(const g of groups){
      const range=g.lo===g.hi?String(g.lo):g.lo+'~'+g.hi;
      const label=labels[t]+(flats.has(t)?'':' +'+range+pct(t))+g.note;
      (g.hold?park:g.keep?pass:fail).push(label);
    }
  }
  const yes=next===15?'보관':'계속 평가';
  return '+'+next+(useRange?' 상승량별. ':' 대표 롤 기준. ')+(pass.length?pass.join(' / ')+'면 '+yes+'. ':'')+
    (park.length?park.join(' / ')+'면 여기서 보관. ':'')+
    (fail.length?fail.join(' / ')+'면 역할 투자는 중단.':'')+
    (row.speedProtected?' 속도 보호는 별도 적용.':'');
}
function speedAdvice(row,stage) {
  if(row.raw.main.type===SP)return stage===15?'속도 주옵 신발 보호. 보관 후 실제 6부위 세팅에서 부옵을 비교.':'속도 주옵 신발 보호. 역할 시험 근거가 없으면 강화는 보류.';
  if(stage===15)return row.uncertainReforge?'현재 속도로 보관. 게임 대장간에서 재련 대상인지 확인.':'속도 부위로 보관. 선턴·후속 영웅 속도 조정 때 비교.';
  const next=stage+3;
  if(reveals[row.raw.rank].includes(next))return '+'+next+'는 새 부옵이 열리는 단계. 속도 보호를 유지하고 다음 분기에 다시 평가.';
  const s=statsOf(row).find(v=>v.type===SP);
  if(!s)return '새 강화 결과로 재평가.';
  const remain=(15-next)/3-reveals[row.raw.rank].filter(step=>step>next).length;
  const eligible=row.reforgeable||row.uncertainReforge;
  const reach=(inc,hit)=>s.value+inc+4*remain+reforge(SP,s.h+(hit?1:0)+remain,eligible);
  if(reach(0,false)>=20)return '+'+next+'에서 다른 줄에 붙어도 속도 20 가능성이 남아 보호. 다음 분기에 다시 확인.';
  const n=Math.max(1,20-reach(0,true));
  return '+'+next+'에서 속도 +'+n+' 이상이면 속도 보호 유지. 그 미만이면 역할 기준 재평가.';
}
function describe(row,roles,peers,index) {
  const a=row.raw,stage=row.enhance,stats=statsOf(row);
  const {best:b,natural,noSpeed,flat}=row.issue ? {best:null,natural:null,noSpeed:false,flat:0} : quality(row,roles,stats,stage,peers);
  let qualityDecision=b?.action||'정리 추천';
  let decision=qualityDecision, reason='',next='', role=b?.s.role.name||'검증된 PvP 배치 없음';
  const isTrial=qualityDecision==='강화 시험';
  const state=b?.s;
  const original=state?.natural||state;
  const g=state?.gem;
  const conversion=!g?null:{
    fromType:g.source.type,fromName:labels[g.source.type],fromValue:g.source.value,sourceHits:g.source.h,
    alreadyModified:g.source.modified,toType:g.t,toName:labels[g.t],min:g.low,max:g.high,
    valueLabel:g.low+'~'+g.high+pct(g.t),gemGrade:'상급',statTier:g.tier,
    hero:state.role.name,when:(stage<15?'+15 도달 후 · 해당 줄 추가 강화 총 1회 이하일 때':'완성 장비')+
      (row.reforgeable?' · 90제 재련 기준':row.raw.level===90?' · 90제':' · 미재련 기준'),
    delta:round(state.ref-original.ref),projectedRoleScore:round(state.ref),basis:stage<15?'현재까지의 강화 횟수 기준. 남은 강화에서 대상 줄의 횟수에 따라 변동.':'현재 횟수에서 상급 변환석 최저치',
    changesQuality:(natural?.action||'정리 추천')!==qualityDecision
  };
  const keyLines=original?original.useful.slice().sort((a,b)=>state.role.w[b.type]*b.value*factor(b.type)-state.role.w[a.type]*a.value*factor(a.type)).map(s=>amount(s.type,s.value)).join(' · '):'';
  if(row.issue) {qualityDecision='원본 확인';decision=qualityDecision; reason=String(row.issue);next='원본 대조 전 보류.';}
  else if(flat>=2) {reason='깡공·깡방·깡생에 추가 강화 합계 '+flat+'회. 타고난 깡옵과 기존 변환 줄은 이 횟수에서 제외.';}
  else if(!b) {reason='이 세트와 주옵을 동시에 쓰는 확인된 PvP 역할이 없음.';}
  else if(!isTrial && noSpeed && stage<15) {reason='속도 세트에 속도 주옵·부옵이 모두 없어 강화 대상에서 제외.';}
  else if(isTrial && b.rasWeaponTrial) {
    reason=keyLines+'. 기라스용 생명력%·치확·치피를 모두 갖춘 보관선 이상의 +15 혼신 무기가 없어 +'+(stage+3)+'까지 시험.';
    next=stage===6?'+9에 도달하면 실제 상승 결과로 일반 투자·보관 기준을 다시 적용.':
      '+'+(stage+3)+'에서 생명력%·치확·치피 중 하나가 오르면 +'+(stage+6)+'까지. 다른 줄에 붙으면 이 시험을 끝내고 일반 기준으로 재평가.';
  } else if(isTrial) {
    reason=keyLines+'. '+(b.focusP>=policy(row).trialPercent/100&&state.focusIndex>=0?'주력 부옵 집중 경로를 포함. ':'')+
      (policy(row).allowConcentration&&sizedFocusRolls(row,state)?'상승량별로 목표에 닿는 모형 비율 ':'대표 상승량으로 목표에 닿는 강화 방향 ')+round(b.p*100)+'%.';
    next=branchGuide(row,roles,stats,stage,peers,state);
  } else if(qualityDecision.includes('보관')) {
    reason=keyLines+'. '+(b.rareConcentration?'핵심 부옵에 검증된 집중 강화. ':b.speedFit?'속도와 해당 영웅의 실사용 부옵이 함께 붙은 완성품. ':
      '세트 효과와 주옵을 함께 쓰는 역할. ')+
      (b.stronger?'동일 세트·부위·주옵에서 역할점수 4점 이상 앞서는 완성품 '+b.stronger+'개 중 미배정·미착용·미잠금 '+b.freeAhead+'개.':'동일 세트·부위·주옵에서 역할점수 4점 이상 앞서는 다른 완성품 0개.');
    next=stage===15?'추가 강화 없이 해당 역할의 세팅에서 비교.':'미보유 역할용 예비. 영입 또는 실제 배치 전까지 강화 보류.';
    if(b.keepAtFloor){
      reason=keyLines+'. +12까지 강화가 전부 유효 줄에 붙었다. 마지막 강화가 어느 줄에 최저치로 붙어도 같은 역할의 완성품 보관 조건을 충족한다(허용된 한 줄 변환 포함).';
      next='현재 +12로 보관. 실제 착용 자리가 생길 때 +15를 결정.';
    }
  } else {
    reason=(keyLines?'이 역할에서 유효한 줄은 '+keyLines+'. ':'')+
      (stage===15?'완성품 보관에 필요한 핵심 부옵 조합·집중도 또는 계정 내 경쟁력 미달.':
        !state.role.trialEligible?'이 빌드는 참고용으로 등록되어 강화 시험 근거에서 제외됨.':
        state.useful.length<policy(row).minUseful&&(!policy(row).allowConcentration||state.focusIndex<0)?'일반 시험 유효 '+policy(row).minUseful+'줄 미달.'+(policy(row).allowConcentration?' 검증된 2줄 몰빵 조건도 미달.':''):
        b.stronger>=4&&b.p>=policy(row).trialPercent/100?'같은 세트·부위·주옵에서 역할점수 4점 이상 높은 완성품 '+b.stronger+'개.':
        !(state.role.owned||state.role.generic)?'미보유 역할 예비로 남길 현재 수치에 미달.':'목표 도달 방향 '+Math.round(b.p*100)+'%로 시험 기준 '+policy(row).trialPercent+'% 미달.');
  }
  if(!row.issue && row.plannedFor) {
    decision='보관';role=row.plannedFor+' · 기존 6부위 배분안';reason='계정의 6부위 동시 배분안에 포함된 동일 장비 ID. '+reason;
    next='기존 배분 재현에 사용. 대체 장비가 생기면 다시 비교.';
  } else if(!row.issue && row.speedProtected && !isTrial) {
    decision='속도 보호';
    reason=(a.main.type===SP?'속도 주옵 신발. ':'현재 속도 '+row.speed+' · +5 롤 제외 상한 '+row.speedCeiling+(row.uncertainReforge?' / 재련 가능할 때 '+row.conditionalSpeedCeiling:'')+'. ')+reason;
    next=speedAdvice(row,stage);
  } else if(!row.issue && qualityDecision==='정리 추천'&&(row.equipped||row.locked)) {
    decision=row.equipped?'교체 후보':'잠금 유지';next=row.equipped?'현재 착용 중. 같은 세팅의 대체품 확보 후 교체.':'잠금 상태를 유지하고 지정한 용도를 확인.';
  }
  if(isTrial && row.speedProtected)reason+=' 속도 최우선 보호 대상.';
  if(conversion) {
    const timing=stage<15?' +15에서 그 줄의 추가 강화가 총 2회가 되면 이 변환 경로 중단.':'';
    reason+=' '+(conversion.changesQuality?'유효 변환을 전제로 판정이 바뀜.':'같은 역할의 완성도를 올리는 선택 변환.')+
      ' '+labels[g.source.type]+' → '+labels[g.t]+' 기준 역할점수 '+round(original.ref)+' → '+round(state.ref)+'(상급석 최저치, 동일 재련 조건).';
    next+=timing;
  }
  if(row.otherworld)next=(next?next+' ':'')+'이계 장비는 직접 처리.';
  if(qualityDecision==='정리 추천'&&decision==='정리 추천'&&!next)next='추가 강화·변환 재료 투입 중단.';
  if(row.completed)next='동일 GEAR의 장비정리 처리완료 기록이 있어 현재 작업 대상에서 제외. '+next;
  const mainText=stage===15?String(a.main.value)+pct(a.main.type):'('+ (a.main.value+pct(a.main.type))+' · +15 내보내기값)';
  return {id:row.id,set:row.set,slot:row.slot,level:a.level,enhance:a.enhance,rank:a.rank,main:{type:a.main.type,name:labels[a.main.type]||a.main.type,value:mainText,currentValue:row.main.value,exportedValue:row.main.exportedValue},
    subs:stats.map(s=>({type:s.type,name:labels[s.type],value:s.value+pct(s.type),numericValue:s.value,rolls:s.h,modified:s.modified})),
    speed:row.speed,speedKnown:row.speedKnown,speedCeiling:row.speedCeiling,conditionalSpeedCeiling:row.conditionalSpeedCeiling,speedProtected:row.speedProtected,uncertainReforge:row.uncertainReforge,
    location:row.location,storage:row.storage,storageKnown:row.storageKnown,equipped:row.equipped,locked:row.locked,otherworld:row.otherworld,
    plannedFor:row.plannedFor,completed:row.completed,actionable:decision==='정리 추천'&&!row.completed&&!row.equipped&&!row.locked&&!row.storage&&!row.otherworld&&!row.issue&&!row.speedProtected,
    qualityDecision,naturalQualityDecision:natural?.action||'정리 추천',decision,role,reason,next,conversion,order:order.indexOf(a.gear)*100000+index,flatHits:row.flatHits,
    fit:!b?null:{profileId:state.role.profileId,heroId:state.role.heroId,owned:state.role.owned,generic:!!state.role.generic,basis:state.role.basis,trialEligible:state.role.trialEligible,useful:original.useful.map(s=>s.type),currentRoleScore:round(original.base),
      roleScoreRecordedReforge:round(original.ref),unit:'독립 역할점수',profile:state.role.name,slotFactor:state.slotAllowance,target:goal(row)+(state.role.conditional?4:0),
      completedPeers:b.coverage,peersAheadByFour:b.stronger,freePeersAheadByFour:b.freeAhead,trialDirectionFraction:isTrial?round(b.p*100)/100:null,
      ...(b.rasWeaponTrial?{trialBasis:'기라스 혼신 무기 대체품 부족'}:{})}};
}
function counts(rows,key) {const result={};for(const row of rows)result[row[key]]=(result[row[key]]||0)+1;return result;}
function reportDate(instant) {
  return new Date(Date.parse(instant)+9*3600_000).toISOString().slice(0,10);
}
function run(gearPath,stageDirectory,settingsFile,contextFile) {
  const settings=loadSettings(settingsFile);
  const context=JSON.parse(fs.readFileSync(contextFile,'utf8'));
  const snapshot=loadSnapshot(gearPath,context),roles=buildRoles(snapshot.heroes,context.heroGoals?.excludedFutureHeroIds),rows=snapshot.rows;
  for (const row of rows) {
    row.settings=settings;
    if(row.equippedHero)row.equipped=roles.findHero(row.equippedHero)?.name||row.equipped;
  }
  const rolesByItem=new Map(rows.map(r=>[r.id,roles.forItem(r.raw)]));
  const peerIndex=makePeerIndex(rows,rolesByItem);
  const items=rows.map((r,i)=>describe(r,rolesByItem.get(r.id),peerIndex.get(signature(r))||new Map(),i));
  const heroGoals=applyPersonalGoals(snapshot,items,context);
  items.sort((a,b)=>(b.speed??0)-(a.speed??0)||a.order-b.order);
  const criteria=[
    '전체 영웅 '+roles.heroes.length+'명 중 이 GEAR에서 확인한 보유 영웅 '+roles.heroes.filter(h=>h.owned).length+'명. 영웅별 장비 기준에서 수록 빌드와 강화 시험 적용 여부를 볼 수 있다.'+(roles.unrecognized.length?' 목록 밖 영웅 코드·이름 '+roles.unrecognized.length+'개.':''),
    'GEAR의 영웅 코드와 PvP 빌드를 대조한다. 장비에 맞는 보유 영웅 빌드가 없으면 공통 PvP 역할을 참고한다. 미보유 후보는 장래 보관 용도로 평가한다.',
    '최신 GEAR 원본 부옵과 강화 이력으로 독립 평가. 같은 세트·부위·주옵의 계정 내 완성품을 같은 영웅 역할로 비교했다. 역할명은 이 한 부위의 배치 후보이며 6부위 교체 지시는 아니다.',
    '원래 옵션으로 먼저 평가한 뒤, 현재 추가 강화 0~1회인 한 줄을 동일 PvP 역할의 주력 부옵으로 바꿔 다시 평가했다. 상급 변환석 범위의 최저치로 보관·강화 판단이 바뀌거나 같은 배치의 완성품이 의미 있게 좋아지는 경우를 표시한다. 깡공·깡방·깡생으로의 변환은 제외한다.',
    '실제 변환은 +15에서만 가능하다. 남은 강화가 변환할 줄에 붙어 총 2회가 되는 방향은 제외했다. 이미 변환한 장비는 그 줄만 다시 바꿀 수 있고, 주옵·다른 부옵과의 중복 및 부위별 금지 옵션을 제외했다. 보호 중인 속도 줄은 유지한다.',
    '역할점수는 유효 % 부옵을 기준으로 속도 ×2, 치확 ×1.6, 치피 ×8/7을 환산하고 주력·보조 옵션의 기여를 구분한다. 깡옵은 0점. 무기·갑옷 등 금지 옵션에는 최대 12%의 부위 보정이 있다. 인게임 노란 장비 점수와 별개의 지표다.',
    '적중셋 목표 '+settings.targetHit+', 치명셋 '+settings.targetCrit+', 기타 '+settings.targetOther+'. 조건부 주옵은 목표 +4. 일반 시험은 같은 PvP 역할 유효 부옵 '+settings.minUseful+'줄과 목표 도달 방향 '+settings.trialPercent+'% 이상을 요구한다. '+(settings.allowConcentration?'검증된 핵심 몰빵은 유효 2줄부터 별도 시험한다.':'몰빵 예외를 끈 상태다.'),
    '기원의 라스를 보유하고 생명력%·치확·치피 세 줄이 모두 있는 보관선 이상의 +15 혼신 무기(재련 역할점수 '+leftKeepScore+' 이상, 깡옵 추가 강화 2회 미만)가 없으면, 같은 세 줄을 타고난 일반 85제 전설 혼신 무기를 +3까지 시험한다. 설정한 유효 줄 수를 충족하고 세 줄에만 강화가 붙으면 +6, +9까지 한 단계씩 진행한다. 다른 줄에 붙거나 +9에 도달하면 일반 기준으로 돌아간다.',
    (settings.allowConcentration?'일반 85제 전설의 검증된 몰빵은 강화될 줄과 상승량을 함께 계산한다. 공·방·생·효적·효저% 4~8, 치확 3~5, 치피 4~7, 속도 2~4를 각각 균등 가중한다. 역할점수 또는 몰빵 목표 중 하나를 달성하면 한 번만 센다. 다른 경우는 대표 상승량 모델이다.':'강화 방향은 대표 상승량으로 평가한다.')+' 실제 성공률과 다를 수 있다. 영웅 +12 새 부옵은 미리 유효 줄로 세지 않으며 무속도 속도셋과 PvE 전용은 시험에서 제외한다.',
    '+12 일반 85제 전설 몰빵 중 유효 3줄 이상에 모든 강화가 붙고 유효 2줄 이상이 성장한 장비는 마지막 한 번의 최저 결과도 본다. 같은 보유 영웅의 주력 용도에서 모든 결과가 보관이고 더 좋은 미배정 완성품이 2개 미만이면 현재 상태로 보관한다. 강화 투자는 별도 판단한다.',
    '속도 주옵 신발과, 기존 속도 부옵이 남은 강화 및 가능한 재련으로 20에 닿는 장비는 최우선 보호한다. 향후 속도 +5는 제외한다. 보호와 강화 추천은 별도다. 속도 16~19 완성품도 실제 역할에 맞는 두 번째 강점과 여분을 비교해 보관한다. 미확정 재련 상한은 조건부로 표기한다.',
    '깡공·깡방·깡생에 실제 추가 강화 합계 2회 이상이면 역할 투자를 중단한다. 착용·잠금·속도 보호가 우선한다. 이계도 품질을 판정하되 직접 정리 후보에서 제외한다.',
    'GEAR의 미완성 강화 수치는 마지막 3강 분기이며 주옵 수치는 +15 기준으로 내보내질 수 있다. 보관함 표기가 없는 미착용품은 실제 위치를 게임에서 확인한다. 처리완료 상태는 작성 시점의 같은 파일 해시 기록이다.'
  ];
  const report={schemaVersion:1,kind:'account-pvp-independent-gear-review',generatedAt:new Date().toISOString(),settings,source:snapshot.source,history:snapshot.history,roleProfiles:roles.profileCount,
    heroCatalog:{heroes:roles.heroes,unrecognized:roles.unrecognized},criteria,summary:{total:items.length,decisions:counts(items,'decision'),quality:counts(items,'qualityDecision'),directCandidates:items.filter(x=>x.actionable).length,
      conversionPlans:items.filter(x=>x.conversion).length,conversionChangesQuality:items.filter(x=>x.conversion?.changesQuality).length,
      completed:items.filter(x=>x.completed).length,otherworld:items.filter(x=>x.otherworld).length,speedProtected:items.filter(x=>x.speedProtected).length},items};
  const records=items.filter(item=>item.actionable);
  if (heroGoals) {
    report.heroGoals=heroGoals;
    criteria.unshift('개인 목표 '+heroGoals.heroes.length+'명 적용. 영웅별 기준으로 판정한 장비 '+heroGoals.matched+'개.',...heroGoals.heroes);
  }
  for(const item of records){
    if(item.decision!=='정리 추천'||item.completed||item.otherworld||item.equipped||item.locked||item.storage||item.speedProtected||item.plannedFor||item.conversion)throw Error('정리 대상과 보호 조건이 다릅니다. '+item.id);
  }
  const exclusions=records.filter(item=>Object.hasOwn(context.excluded,item.id)).map(item=>({id:item.id,reasons:context.excluded[item.id]}));
  report.cleanupImport={requestedCount:records.length,eligibleCount:records.length-exclusions.length,excludedIds:exclusions.map(row=>row.id),exclusions};
  report.records=records.map(item=>({id:item.id,status:item.decision}));
  report.summary.sourceSha256=snapshot.source.sha256;
  report.summary.reportDate=reportDate(report.generatedAt);
  fs.writeFileSync(path.join(stageDirectory,'장비판정.json'),JSON.stringify(report),'utf8');
  render(report,path.join(stageDirectory,'장비판정.html'),snapshot,context);
}
if(require.main===module) {
  try {
    const {values}=parseArgs({options:{gear:{type:'string'},stage:{type:'string'},settings:{type:'string'},context:{type:'string'}}});
    run(values.gear,values.stage,values.settings,values.context);
  }catch(error){console.error(error.message);process.exitCode=1;}
}
