'use strict';
const gems = require('./mod-gems.json');

const HP = 'HealthPercent', DEF = 'DefensePercent', ATK = 'AttackPercent';
const RES = 'EffectResistancePercent', EFF = 'EffectivenessPercent', SPD = 'Speed';
const CRIT = 'CriticalHitChancePercent', DMG = 'CriticalHitDamagePercent';
const SLOT_NAMES = ['Weapon','Helmet','Armor','Necklace','Ring','Boots'];
const disp = {[HP]:'생명%', [DEF]:'방어%', [ATK]:'공격%', [RES]:'효저', [EFF]:'효적', [SPD]:'속도', [CRIT]:'치확', [DMG]:'치피'};
const keyNames = {hp:'생명', def:'방어', atk:'공격', chc:'치확', chd:'치피', efr:'효저', eff:'효적', spd:'속도'};
function sumLines(lines) {
  const s = {};
  for (const {type,value} of lines) s[type] = (s[type] || 0) + value;
  return s;
}
function bonus(type, hits) {
  if (type === CRIT) return hits + 1;
  if (type === SPD) return [0,1,2,3,4,4][hits];
  if (type === DMG) return [1,2,3,4,6,7][hits];
  return type.endsWith('Percent') ? [1,3,4,5,7,8][hits] : 0;
}
function projected(row) {
  return sumLines(row.subs.map(s=>({type:s.type, value:s.value+(row.reforgeable?bonus(s.type,s.hits):0)})));
}
function showStats(s, keys) {
  return keys.filter(k=>s[k]>0).map(k=>disp[k].replace('%','')+' '+s[k]+(k===SPD?'':'%')).join(' · ');
}
function goalText(hero) {
  return Object.entries(hero.goals).map(([k,v])=>(keyNames[k] || k)+' '+v.toLocaleString('ko-KR')).join(' · ');
}
function allowed(row, hero) {
  return hero?.sets?.[row.setId] > 0;
}
function keep(role,reason,next) { return {quality:'보관',role,reason,next}; }
function compatibleMain(row, axes) {
  return ['Weapon','Helmet','Armor'].includes(row.slotId) || axes.includes(row.main.type);
}
function heroGrade(row, item, heroes) {
  const {estel,yufine,arunka,ras} = heroes;
  const s = projected(row);
  const v = k=>s[k] || 0;
  const statDetails = keys=>(row.reforgeable?'90 재련 시 ':'현재 ')+showStats(s,keys)+'. ';
  if (row.enhance===15) {
    const tanks = [yufine,arunka].filter(h=>allowed(row,h));
    const names = tanks.map(h=>h.name).join(' / ');
    if (allowed(row,estel) && row.slotId==='Weapon' && v(HP)>=28 && v(DMG)>=12 && v(RES)>=6) {
      return keep(estel.name+' · '+row.set+' 생명·치피 무기',statDetails([HP,DMG,RES])+goalText(estel)+'에 쓰는 세 부옵이다.','생명·치피·효저를 유지하고 반격4·면역2의 해당 부위와 비교.');
    }
    if (tanks.length && row.slotId==='Armor' && v(HP)>=20 && v(RES)>=20) {
      const prior = row.subs.find(s=>s.modified);
      const swap = !v(DEF) && row.subs.find(s=>(!prior || s.type===prior.type) && [EFF,CRIT].includes(s.type) && s.hits<=1);
      return keep(names+' · '+row.set+' 생명·효저 갑옷',statDetails([HP,RES])+'저항과 생명을 동시에 확보하는 기사 후보.',
        swap?'착용 시 방어가 부족하면 '+disp[swap.type]+' → 방어% 상급 변환을 비교.':'그대로 사용. 같은 세트 두 부위를 맞춘 뒤 최종 방어 확인.');
    }
    if (tanks.length && row.main.type===SPD && row.slotId==='Boots' && v(HP)>=18 && v(RES)>=15 && (v(DMG)>=12 || v(DEF)>=12)) {
      return keep(names+' · '+row.set+' 생명·효저 속신',statDetails([HP,DEF,RES,DMG,EFF])+'속도 주옵과 생명·저항을 확보한다.',
        '속도 주옵 보호. 탱커의 방어와 에스텔의 치피 중 필요한 쪽에 맞춰 기존 속신과 직접 비교.');
    }
    if (allowed(row,ras) && row.setId==='FervorSet' && compatibleMain(row,[HP,DEF,DMG,CRIT,SPD]) &&
        v(HP)>0 && v(CRIT)>0 && v(DMG)>0 && v(HP)+1.6*v(CRIT)+(8/7)*v(DMG)>=55) {
      return keep(ras.name+' · 혼신 생명 치명딜러',statDetails([HP,CRIT,DMG])+'혼신 2세트에서 생명 기반 피해와 치명 두 수치를 함께 챙긴다.',
        '혼신 두 번째 부위와 조합해 '+goalText(ras)+'에 가까워지는지 비교.');
    }
    return;
  }
  // Attach a named checkpoint only when the general engine found a viable route.
  if (item.qualityDecision!=='강화 시험' || item.conversion || row.subs.some(s=>s.modified)) return;
  if (row.setId==='SpeedSet' && !v(SPD) && row.main.type!==SPD) return;
  let hero, best;
  if (allowed(row,ras) && row.setId==='FervorSet' && [HP,CRIT,DMG].every(k=>v(k)) && compatibleMain(row,[HP,DEF,SPD,CRIT,DMG])) {
    hero=ras; best=[HP,CRIT,DMG];
  } else if (allowed(row,estel) && [HP,DMG,RES].every(k=>v(k)) && compatibleMain(row,[HP,DEF,SPD,DMG,RES])) {
    hero=estel; best=[HP,DMG,RES,DEF];
  } else {
    hero=[yufine,arunka].find(h=>allowed(row,h));
    if (!hero || !v(HP) || !v(RES) || !(v(DEF)||v(SPD)) || !compatibleMain(row,[HP,DEF,SPD,RES])) return;
    best=[HP,RES,DEF,SPD];
  }
  const wanted=best.filter(k=>v(k));
  const wasted=row.subs.reduce((n,line)=>n+(wanted.includes(line.type)?0:line.hits),0);
  if(wasted>1 || row.enhance>=9 && !row.subs.some(s=>wanted.includes(s.type) && s.hits>=2))return;
  return {quality:'강화 시험',role:hero.name+' · '+row.set+' '+row.slot,reason:goalText(hero)+' 목표의 '+wanted.map(k=>disp[k]).join('·')+' 유효옵. '+item.reason,
    next:item.next || ('+'+(row.enhance+3)+'에서 '+wanted.map(k=>disp[k]).join('·')+' 상승량으로 다시 판정.')};
}

function redundant(row,item,peers,heroes) {
  if (row.setId!=='ImmunitySet' || row.enhance!==15 || row.equipped || row.locked || row.speedProtected || row.plannedFor ||
      item.conversion || item.qualityDecision==='원본 확인' || !peers.length) return;
  const s=projected(row);
  const candidates=peers.filter(p=>p.row.id!==row.id && p.row.slotId===row.slotId);
  const check=(p,k)=>p.s[k]||0;
  let evidence, role;
  if (row.slotId==='Helmet' && s[DEF]>=12 && s[DEF]<=26 && s[EFF]>=14 && s[EFF]<=25 && s[ATK]>0 && s[ATK]<=20 && s[SPD]<=3 &&
      // Only displace a generic fast controller hypothesis or an already rejected item.
      (item.qualityDecision==='정리 추천' || /고속|전술형 콜리/.test(item.role))) {
    const specialist=candidates.find(p=>check(p,DEF)>=s[DEF]*.75 && check(p,EFF)>=s[EFF]+4 && check(p,SPD)>=s[SPD]+3 && check(p,RES)>=5);
    const bulky=candidates.find(p=>p!==specialist && check(p,HP)>=15 && check(p,DEF)>=6 && check(p,EFF)>=s[EFF]*.8 && check(p,SPD)>=s[SPD]+5);
    if (specialist && bulky) {evidence=[specialist,bulky];role='저속 혼합 투구';}
  }
  if (row.slotId==='Weapon' && s[HP]>0 && s[HP]<=27 && s[ATK]>0 && s[ATK]<=21 && s[DMG]>0 && s[DMG]<=8 && s[SPD]<=3 &&
      (item.qualityDecision==='정리 추천' || /생명.*치명|공격.*치명/.test(item.role))) {
    const life=candidates.find(p=>check(p,HP)>=s[HP]+3 && check(p,DMG)>=s[DMG]+4 && (check(p,RES)>=7 || check(p,CRIT)>=8));
    const dmg=candidates.find(p=>p!==life && check(p,ATK)>=s[ATK]*.8 && check(p,DMG)>=s[DMG]+8 && check(p,CRIT)>=7 && check(p,SPD)>=s[SPD]);
    if (life && dmg) {evidence=[life,dmg];role='공격·생명 혼합 무기';}
  }
  if (!evidence || !Object.values(heroes).some(h=>allowed(row,h))) return;
  return {quality:'정리 추천',role:'면역 · '+role,reason:'같은 면역 '+row.slot+' 두 개로 역할을 각각 충당한다. '+
    evidence.map(p=>'#'+p.row.id+' ('+showStats(p.s,[HP,DEF,ATK,CRIT,DMG,SPD,EFF,RES])+')').join(' / ')+'.',
    next:'+15 수동 정리 후보. 대체품을 동시에 써야 하면 해당 부위부터 다시 비교.',
    caseStudy:{otherItemIds:evidence.map(p=>p.row.id)}};
}

function statTotals(hero, fixed, candidateMain, lines, rounded=true) {
  const raw = sumLines([...fixed.flatMap(x=>[x.raw.main,...x.subs]),candidateMain,...lines]);
  for(const [k,v] of Object.entries(hero.bonus||{})) raw[k]=(raw[k]||0)+v;
  const b=hero.base, stat=k=>raw[k]||0;
  const result={};
  for (const [key,typ] of [['hp','Health'],['def','Defense'],['atk','Attack']]) {
    const value=b[key]*(1+stat(typ+'Percent')/100)+stat(typ);
    result[key]=rounded?Math.floor(value+1e-8):value;
  }
  Object.assign(result,{spd:b.spd+stat(SPD),chc:Math.min(100,b.chc+stat(CRIT)),chd:Math.min(350,b.chd+60+stat(DMG)),eff:b.eff+stat(EFF),efr:b.efr+stat(RES)});
  return result;
}
function destructionImmunity(hero) {
  return hero?.sets?.DestructionSet===4 && hero.sets.ImmunitySet===2 && Object.keys(hero.sets).length===2;
}
function ringTrials(row, hero, supports) {
  if (!hero?.base || !destructionImmunity(hero) ||
      row.setId!=='DestructionSet' || row.slotId!=='Ring' || row.main.type!==HP || row.rank!=='Epic' ||
      ![6,9,12,15].includes(row.enhance) || ![85,88,90].includes(row.level) || row.uncertainReforge || !supports) return;
  const stats=row.subs;
  if (stats.length!==4 || !stats.some(s=>s.type===CRIT && s.hits>=2) ||
      !stats.some(s=>s.type===DMG) || !stats.some(s=>s.type===SPD) || !stats.some(s=>s.type===ATK || s.type===DEF))return;
  const left=(15-row.enhance)/3;
  const value=(line)=>line.type===SPD?3:line.type===CRIT?(row.otherworld||row.level===88?5:4):
    line.type===DMG?(row.otherworld||row.level===88?6:5):(row.otherworld||row.level===88?7:6);
  const mainFinal=row.reforgeable||row.level===90?65:row.level===88?65:60;
  // The same high-level main is used only for a scaled HP% ring; overflow is checked by the source adapter.
  const main={type:HP,value:row.enhance===15&&!row.reforgeable?row.main.value:mainFinal};
  const limit=Object.entries(hero.goals||{});
  if (!limit.length || limit.some(([k,v])=>!Object.hasOwn(keyNames,k)||typeof v!=='number'||v<=0)) return;
  const steps=new Array(4).fill(0), next=new Set(), winners=[], routes=[];
  function recurse(index,remaining) {
    if(index<3) {
      for(let n=0;n<=remaining;n++){steps[index]=n;recurse(index+1,remaining-n);}
      return;
    }
    steps[3]=remaining;
    const final=stats.map((l,i)=>({type:l.type,hits:l.hits+steps[i],value:l.value+steps[i]*value(l)+(row.reforgeable?bonus(l.type,l.hits+steps[i]):0)}));
    const tryOpts=[{lines:final,gem:null}];
    const prior=stats.find(s=>s.modified);
    if (!final.some(s=>s.type===DEF)) for(let i=0;i<4;i++) {
      const old=final[i];
      if(old.hits>1 || (prior && prior.type!==old.type) || ![ATK,DMG].includes(old.type))continue;
      const [low,high]=gems[row.reforgeable || row.level===90?'reforged':'unreforged'][DEF][old.hits];
      tryOpts.push({lines:final.map((s,j)=>i===j?{...s,type:DEF,value:low}:s),gem:{old:old.type,new:DEF,low,high}});
    }
    routes.push({steps:[...steps],options:tryOpts});
  }
  recurse(0,left);
  const collect = (route, candidate, fixed) => {
    if(!fixed)return false;
    const result=statTotals(hero,fixed,main,candidate.lines);
    if(!limit.every(([k,minimum])=>result[k]>=minimum))return false;
    for(let i=0;i<4;i++)if(route.steps[i]>0)next.add(stats[i].type);
    winners.push({steps:route.steps,stats:result,gem:candidate.gem,fixed});
    return true;
  };
  if(supports.preferred)for(const route of routes)route.options.some(option=>collect(route,option,supports.preferred));
  if(!winners.length) {
    for(const route of routes)route.options.some(option=>collect(route,option,supports.lookup(main,option.lines)));
  }
  if (!winners.length) return;
  // Reward a balanced, reproducible example. It carries no probability claim.
  const complexity=w=>[Number(!!w.gem),Math.max(...w.steps),w.steps[stats.findIndex(s=>s.type===SPD)],-w.stats.chd];
  winners.sort((a,b)=>{const aa=complexity(a),bb=complexity(b);return aa.reduce((cmp,v,i)=>cmp || v-bb[i],0);});
  const w=winners[0];
  const rollText=w.steps.map((n,i)=>n?disp[stats[i].type]+' +'+value(stats[i])+'×'+n:null).filter(Boolean).join(' · ');
  const gemText=w.gem?'상급 변환 '+disp[w.gem.old]+' → 방어 '+w.gem.low+'~'+w.gem.high+'% (최저값 계산)':'변환 없이 사용';
  const suffix=row.otherworld?' 이계 장비는 직접 처리.':'';
  return {quality:left?'강화 시험':'보관',role:hero.name+' · 파멸 생명% 반지',
    reason:'동일 GEAR의 +15 다섯 부위와 파멸4·면역2를 확인. '+[rollText,row.reforgeable?'90 재련':null,gemText].filter(Boolean).join(' → ')+
      '. 예상 스탯은 '+limit.map(([k])=>keyNames[k]+' '+w.stats[k]).join(' · ')+'. 다른 영웅의 착용품 이동이 포함될 수 있다.',
    next:left?'+'+(row.enhance+3)+' '+[...next].map(k=>disp[k]).join(' / ')+'에 붙으면 실측 수치로 재판정. 다음 강화에서 목표 경로가 사라지면 투자 중단.'+suffix:gemText+'.'+suffix,
    caseStudy:{example:rollText,reforge:row.reforgeable,gem:w.gem,stats:w.stats,sets:hero.sets,otherItemIds:w.fixed.map(r=>r.id),otherItems:w.fixed.map(r=>({id:r.id,owner:r.equipped,reforge:false})),rule:'실물 5부위와 목표 도달을 검증한 조건부 예시. 강화 성공 확률은 산출하지 않음.'}};
}
function compareFinishedRings(verified) {
  const finished=verified.filter(({row})=>row.enhance===15).map(({row,grade})=>{
    const study=grade.caseStudy;
    const equipped=[{id:row.id,owner:row.equipped},...study.otherItems].filter(r=>r.owner);
    return {id:row.id,stats:study.stats,reforge:study.reforge,gem:study.gem,otherItemIds:study.otherItemIds,equipped};
  });
  const cost=alt=>Number(!!alt.reforge)+Number(!!alt.gem);
  finished.sort((a,b)=>cost(a)-cost(b) || a.equipped.length-b.equipped.length || a.id.localeCompare(b.id));
  if(!finished.length)return;
  const best=finished[0];
  const materials=[best.reforge?'반지 90 재련':null,best.gem?'상급 '+disp[best.gem.old]+' → '+disp[best.gem.new]+' 변환':null].filter(Boolean);
  const method=materials.length?materials.join(' 및 ')+' 후':'추가 강화·재련·변환 없이';
  const owners=best.equipped.length?' 현재 착용품 '+best.equipped.length+'개가 포함된 조합이다.':' 여섯 부위 모두 미착용이다.';
  for(const {row,grade} of verified)if(row.enhance<15){
    const step=grade.next;
    grade.caseStudy.finishedAlternative=best;
    grade.reason+=' 이미 보유한 +15 반지 #'+best.id+' 조합도 '+method+' 목표에 닿는다.'+owners;
    grade.next='+15 #'+best.id+' 조합을 먼저 비교. 다른 영웅 장비를 유지하려고 대안이 필요할 때만 시험. '+step;
  }
}
function supportOptions(hero, rows, items) {
  if(!destructionImmunity(hero) || !hero.base || !hero.goals)return;
  const goals=Object.entries(hero.goals);
  if(!goals.length || goals.some(([k,v])=>!Object.hasOwn(keyNames,k)||!Number.isFinite(v)||v<=0||!Number.isFinite(hero.base[k])))return;
  if((hero.goals.chc||0)>100 || (hero.goals.chd||0)>350)return;
  const approved=rows.filter(r=>!r.issue && !r.completed && r.enhance===15 && r.flatHits<2 && r.slotId!=='Ring' &&
    items.get(r.id)?.qualityDecision==='보관' && !items.get(r.id)?.conversion?.changesQuality && ['DestructionSet','ImmunitySet'].includes(r.setId));
  const ids=new Set(Array.isArray(hero.supportIds)?hero.supportIds.map(String):[]);
  const found=approved.filter(r=>ids.has(r.id));
  const slots=SLOT_NAMES.filter(s=>s!=='Ring');
  const preferred=found.length===5 && slots.every(slot=>found.some(r=>r.slotId===slot)) &&
    found.filter(r=>r.setId==='ImmunitySet').length===2?found:null;
  const mapKeys={atk:'Attack',hp:'Health',def:'Defense',chc:CRIT,chd:DMG,spd:SPD,eff:EFF,efr:RES};
  const pools=new Map();
  for(const row of approved) {
    const id=row.slotId+'/'+row.setId, group=pools.get(id)||[];
    const sum=sumLines([row.raw.main,...row.subs]);
    const vector=goals.map(([k])=>{
      const type=mapKeys[k], flat=sum[type]||0;
      return ['hp','def','atk'].includes(k)?flat+hero.base[k]*(sum[type+'Percent']||0)/100:flat;
    });
    // For this slot and this set only, a piece that loses on every requested stat is redundant.
    if(group.some(p=>p.vector.every((n,i)=>n>=vector[i])))continue;
    pools.set(id,[...group.filter(p=>!vector.every((n,i)=>n>=p.vector[i])),{row,vector}]);
  }
  const layouts=[];
  for(let first=0;first<slots.length;first++)for(let second=first+1;second<slots.length;second++) {
    const groups=slots.map((slot,i)=>pools.get(slot+'/'+(i===first||i===second?'ImmunitySet':'DestructionSet')));
    if(groups.some(g=>!g?.length))continue;
    groups.sort((a,b)=>a.length-b.length);
    const ceilings=[...groups,[]].map(()=>goals.map(()=>0));
    for(let j=groups.length-1;j>=0;j--)ceilings[j]=goals.map((_,i)=>ceilings[j+1][i]+Math.max(...groups[j].map(p=>p.vector[i])));
    layouts.push({groups,ceilings});
  }
  if(!layouts.length)return;
  function lookup(main,lines) {
    const start=statTotals(hero,[],main,lines,false);
    const need=goals.map(([k,v])=>v-start[k]);
    for(const {groups,ceilings} of layouts) {
      // Each set layout gets its own budget so a difficult layout cannot starve the other nine.
      let budget=700;
      const chosen=[];
      function search(i,remaining) {
        if(--budget<0 || remaining.some((n,k)=>n>ceilings[i][k]+1e-8))return;
        if(i===groups.length)return [...chosen];
        const usefulness=p=>p.vector.reduce((score,v,k)=>score+Math.min(Math.max(0,remaining[k]),v)/goals[k][1],0);
        const candidates=groups[i].map(p=>({p,score:usefulness(p)})).sort((a,b)=>b.score-a.score);
        for(const {p} of candidates) {
          chosen[i]=p.row;
          const built=search(i+1,remaining.map((n,k)=>n-p.vector[k]));
          if(built)return built;
          if(budget<=0)break;
        }
      }
      const built=search(0,need);
      if(built)return built;
    }
  }
  return {preferred,lookup};
}
function findRoleGrades(snapshot, items, config) {
  const policy=config?.roleGoals || config;
  const result=new Map();
  if (!policy?.heroes || !Array.isArray(snapshot?.rows) || !Array.isArray(items))return result;
  const byId=new Map(items.map(i=>[String(i.id),i]));
  const rows=snapshot.rows.filter(r=>byId.has(r.id) && !r.issue && !r.completed && r.flatHits<2 && r.level>0);
  const peers=rows.filter(r=>r.enhance===15 && r.setId==='ImmunitySet' && byId.get(r.id).qualityDecision==='보관' && !byId.get(r.id).conversion?.changesQuality)
    .map(row=>({row,s:projected(row)}));
  const supports=supportOptions(policy.heroes.ilynav,rows,byId);
  const verifiedRings=[];
  for (const row of rows) {
    const item=byId.get(row.id);
    if(item.qualityDecision==='원본 확인')continue;
    const ring=ringTrials(row,policy.heroes.ilynav,supports);
    if(ring)verifiedRings.push({row,grade:ring});
    const advice=ring || heroGrade(row,item,policy.heroes) ||
      (policy.compareImmunityPeers===true && redundant(row,item,peers,policy.heroes));
    if(advice) result.set(row.id,advice);
  }
  compareFinishedRings(verifiedRings);
  return result;
}
module.exports={findRoleGrades};
