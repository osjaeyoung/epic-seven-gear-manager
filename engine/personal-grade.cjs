'use strict';

const {findCeciliaTrials} = require('./bceci-goal.cjs');
const {findRoleGrades} = require('./hero-role-goals.cjs');
const {findArunkaReserves} = require('./arunka-necklace.cjs');
const {sets} = require('./source.cjs');

const labels = {hp:'생명',def:'방어',spd:'속도',chc:'치확',chd:'치피',eff:'적중',efr:'저항',atk:'공격'};
const knownRoles = ['yufine','arunka','estel','ras','ilynav'];

function validGoal(test, message) {
  if (!test) throw Error('영웅 목표 파일 확인 · '+message);
}
function positive(value) {
  return Number.isFinite(value) && value>0;
}
function idList(value) {
  return Array.isArray(value) && value.every(id=>typeof id==='string' && id.length>0) &&
    new Set(value).size===value.length;
}

function descriptions(config) {
  validGoal(config?.version===1,'지원하는 version은 1입니다.');
  const rows=[];
  if (config.cecilia && config.cecilia.enabled!==false) {
    const c=config.cecilia;
    validGoal(positive(c.hp)&&positive(c.def),'바세실의 생명·방어 목표를 확인하세요.');
    for (const ids of [c.supportIds,c.reservedIds]) validGoal(ids==null || idList(ids),'바세실 비교 장비 ID를 확인하세요.');
    rows.push('바니걸 메이드 세실리아 · 추격2 면역2 · 생명 '+c.hp+' 방어 '+c.def);
  }
  if (config.roleGoals) {
    validGoal(typeof config.roleGoals.heroes==='object' && config.roleGoals.heroes!==null,'heroes 항목이 필요합니다.');
    for (const [key,hero] of Object.entries(config.roleGoals.heroes)) {
      validGoal(knownRoles.includes(key) && typeof hero?.name==='string' && hero.name.trim(),'지원 영웅과 이름을 확인하세요. '+key);
      const goals=Object.entries(hero.goals||{}), pieces=Object.entries(hero.sets||{});
      validGoal(goals.length && goals.every(([stat,n])=>Object.hasOwn(labels,stat)&&positive(n)),hero.name+' 능력치 목표를 확인하세요.');
      validGoal(pieces.length && pieces.every(([set,n])=>Object.hasOwn(sets,set)&&[2,4,6].includes(n)) &&
        pieces.reduce((n,[,count])=>n+count,0)<=6,hero.name+' 세트 부위 수를 확인하세요.');
      if (key==='arunka' && hero.supportIds!=null) validGoal(idList(hero.supportIds) && hero.supportIds.length===5,
        hero.name+' 예비 목걸이와 비교할 다섯 부위를 확인하세요.');
      if (key==='ilynav') validGoal(idList(hero.supportIds) && hero.supportIds.length===5 &&
        ['hp','def','atk','chc','chd','spd'].every(s=>positive(hero.base?.[s])),hero.name+' 기본 스탯과 비교할 다섯 부위를 확인하세요.');
      rows.push(hero.name+' · '+pieces.map(([set,n])=>sets[set]+n).join(' ')+' · '+goals.map(([s,n])=>labels[s]+' '+n).join(' '));
    }
  }
  validGoal(rows.length>0||config.excludedFutureHeroIds?.length>0,'사용할 영웅 목표가 없습니다.');
  return rows;
}

function applyProposal(item,row,value) {
  if (row.issue || row.completed || row.plannedFor || row.flatHits>=2) return false;
  const {quality,role,reason,next,caseStudy}=value;
  if (!['강화 시험','보관','정리 추천'].includes(quality) || !role || !reason || !next)
    throw Error('영웅별 판정의 결과 형식을 확인하세요. '+row.id);
  if (quality==='강화 시험' && (row.enhance>=15 || (row.setId==='SpeedSet'&&!row.speedProtected&&!row.speed))) return false;
  let decision=quality;
  if (row.speedProtected && quality!=='강화 시험') decision='속도 보호';
  else if (quality==='정리 추천' && row.equipped) decision='교체 후보';
  else if (quality==='정리 추천' && row.locked) decision='잠금 유지';
  Object.assign(item,{qualityDecision:quality,naturalQualityDecision:quality,decision,role,reason,next,
    fit:null,conversion:null,personalGoal:true,
    actionable:decision==='정리 추천' && !row.locked && !row.equipped && !row.speedProtected && !row.storage && !row.otherworld});
  if (caseStudy) item.caseStudy=caseStudy;
  else delete item.caseStudy;
  return true;
}

function applyPersonalGoals(snapshot,items,context) {
  const config=context.heroGoals;
  if (config===undefined) return null;
  const heroes=descriptions(config);
  const byId=new Map(items.map(item=>[item.id,item]));
  const rows=new Map(snapshot.rows.map(row=>[row.id,row]));
  const affected=new Set();
  function apply(proposals) {
    for (const [id,value] of proposals) {
      if (applyProposal(byId.get(id),rows.get(id),value)) affected.add(id);
    }
  }
  if (config.roleGoals) {
    apply(findRoleGrades(snapshot,items,config.roleGoals));
    apply(findArunkaReserves(snapshot,items,config.roleGoals.heroes.arunka));
  }
  if (config.cecilia && config.cecilia.enabled!==false) apply(findCeciliaTrials(snapshot,items,config.cecilia));
  return {sha256:context.heroGoalsSha256,heroes,matched:affected.size};
}
module.exports={applyPersonalGoals};
