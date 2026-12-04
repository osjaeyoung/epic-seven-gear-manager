'use strict';

// Level 60, fully awakened B. Maid Cecilia, SSS self-imprint (+21% HP).
// The account goal is measured without artifact stats or team imprints.
const BASE_HP = 6034, BASE_DEF = 775, BASE_SPEED = 100;
const HP = 'HealthPercent', DEF = 'DefensePercent';
const SUPPORT_SLOTS = ['Weapon', 'Helmet', 'Armor', 'Necklace', 'Boots'];
const REQUIRED = ['PursuitSet', 'ImmunitySet'];
const REF_PERCENT = [0, 1, 3, 4, 5, 7, 8];
const REF_SPEED = [0, 0, 1, 2, 3, 4, 4];
const MAIN_90 = {Health:2835, Defense:310, HealthPercent:65, DefensePercent:65, Speed:45};
const WHOLE = value => Math.floor(value + 1e-8);

function reforgeBonus(type, rolls) {
  if (type === 'Health') return rolls * 56;
  if (type === 'Defense') return rolls * 9;
  if (type === 'Speed') return REF_SPEED[rolls];
  if (type === HP || type === DEF) return REF_PERCENT[rolls];
  return 0;
}

function canReforge(row) {
  if (row.level !== 85 || !row.reforgeable || row.subs.some(s=>s.modified)) return false;
  // Treat unidentified event/otherworld equipment at its native stats.
  return row.raw?.reforgeable === true || (/^ec[wbpgdq]6[whanrb]$/.test(row.raw?.code) &&
    /^cra6_/.test(row.raw?.mainStatId));
}

function witnessedReforges(rows) {
  const codes = new Set();
  const rawTypes = {speed:'Speed', max_hp:'Health', max_hp_rate:HP, def:'Defense', def_rate:DEF,
    att:'Attack', att_rate:'AttackPercent', cri:'CriticalHitChancePercent', cri_dmg:'CriticalHitDamagePercent',
    res:'EffectResistancePercent', acc:'EffectivenessPercent'};
  for (const r of rows) {
    const code = r.raw?.code || '';
    if (r.issue || r.level!==90 || r.enhance!==15 || !code.endsWith('_u') ||
        r.subs.length!==4 || r.subs.some(s=>!s.verified||s.modified)) continue;
    const gains = new Map();
    for (const [key,delta,op] of r.raw.op.slice(1)) {
      if (op!=='u' || !rawTypes[key]) continue;
      const type = rawTypes[key];
      gains.set(type,(gains.get(type)||0)+delta*(type.endsWith('Percent')?100:1));
    }
    if (r.subs.every(s=>{
      let expected = reforgeBonus(s.type,s.rolls);
      if (s.type==='Attack') expected=11*s.rolls;
      else if (s.type==='CriticalHitChancePercent') expected=s.rolls;
      else if (s.type==='CriticalHitDamagePercent') expected=[0,1,2,3,4,6,7][s.rolls];
      else if (s.type.endsWith('Percent')) expected=REF_PERCENT[s.rolls];
      return Math.abs((gains.get(s.type)||0)-expected)<1e-7;
    })) codes.add(code.slice(0,-2));
  }
  return codes;
}

function piece(row, extraHPHits = 0) {
  const stats = {hp:0, def:0, spd:0};
  function add(type, value) {
    if (type === 'Health') stats.hp += value;
    if (type === 'Defense') stats.def += value;
    if (type === HP) stats.hp += BASE_HP * value / 100;
    if (type === DEF) stats.def += BASE_DEF * value / 100;
    if (type === 'Speed') stats.spd += value;
  }
  const forged = canReforge(row);
  add(row.main.type, forged && MAIN_90[row.main.type] !== undefined
    ? MAIN_90[row.main.type] : row.main.exportedValue);
  let hpPercent = 0;
  for (const s of row.subs) {
    const hits = s.type === HP ? extraHPHits : 0;
    // +7 is a trial target, never a guaranteed increase. Other future hits
    // are assigned no credited stats in the displayed witness.
    const value = s.value + 7 * hits + (forged ? reforgeBonus(s.type, s.rolls + hits) : 0);
    add(s.type, value);
    if (s.type === HP) hpPercent = value;
  }
  return {...stats, hpPercent, id:row.id, set:row.setId, slot:row.slotId, forged};
}

const EMPTY = {hp:0, def:0, spd:0, parts:[], sets:{}};
function append(build, part) {
  const sets = {...build.sets, [part.set]:(build.sets[part.set] || 0) + 1};
  return {hp:build.hp + part.hp, def:build.def + part.def, spd:build.spd + part.spd,
    sets, parts:[...build.parts,part]};
}

function score(build, ring) {
  const all = append(build,ring), n = key => all.sets[key] || 0;
  if (REQUIRED.some(key => n(key) < 2)) return null;
  // Four mandatory pieces leave at most one additional two-piece bonus.
  const hpBonus = 20 * Math.floor(n('HealthSet') / 2) - 10 * Math.floor(n('TorrentSet') / 2);
  const defBonus = 20 * Math.floor(n('DefenseSet') / 2);
  const rawHP = BASE_HP * (121 + hpBonus) / 100 + all.hp;
  return {hp:WHOLE(rawHP), rawHP,
    def:WHOLE(BASE_DEF * (100 + defBonus) / 100 + all.def), spd:WHOLE(BASE_SPEED + all.spd)};
}

function setKey(build) {
  const n = key => build.sets[key] || 0;
  return [...REQUIRED.map(key => Math.min(2,n(key))), n('HealthSet'), n('DefenseSet'), n('TorrentSet')].join('/');
}

function frontier(builds) {
  const groups = new Map();
  for (const b of builds) {
    const key = setKey(b);
    if (!groups.has(key)) groups.set(key,[]);
    groups.get(key).push(b);
  }
  const kept = [];
  for (const group of groups.values()) {
    group.sort((a,b) => b.hp-a.hp || b.def-a.def || b.spd-a.spd);
    let bestDefense = -Infinity;
    for (const b of group) {
      if (b.def <= bestDefense) continue;
      bestDefense = b.def;
      kept.push(b);
    }
  }
  return kept;
}

function supportsBySet(pools, set, slots) {
  let builds = [EMPTY];
  for (let i = 0; i < slots.length; i++) {
    const remaining = slots.length-i-1;
    const expanded = [];
    for (const build of builds) {
      for (const part of pools.get(slots[i])) {
        const next = append(build,part);
        const needed = REQUIRED.reduce((total,k) => total+Math.max(0,2-(k===set?1:0)-(next.sets[k]||0)),0);
        if (needed <= remaining) expanded.push(next);
      }
    }
    builds = frontier(expanded);
  }
  return builds;
}

function canTry(row) {
  if (row.issue || row.completed || row.flatHits >= 2 || row.rank !== 'Epic' ||
      ![85,88,90].includes(row.level) || !['Ring','Helmet'].includes(row.slotId) || row.main.type !== 'Health' ||
      !REQUIRED.includes(row.setId) || row.subs.length !== 4 ||
      !row.subs.every(s => s.verified && !s.modified)) return false;
  if (row.slotId==='Helmet' && row.setId!=='ImmunitySet') return false;
  const line = row.subs.find(s=>s.type===HP);
  if (!line || !row.subs.some(s=>s.type===DEF)) return false;
  if (row.enhance===15) return true;
  const hpHits = line.hits;
  if (row.enhance===3 && !hpHits && !row.subs.some(s=>s.type===DEF && s.hits===1)) return false;
  if (row.enhance>=6 && !hpHits) return false;
  if (row.enhance>=9) {
    // Recover a real +9 checkpoint from the operation log even after +12.
    const initial = row.raw.op.slice(1,5).find(e=>e[0]==='max_hp_rate');
    const hpAtNine = row.raw.op.slice(5,8).filter(e=>e[0]==='max_hp_rate');
    if (!initial || hpAtNine.length < 2 || hpAtNine.reduce((n,e)=>n+e[1]*100,0) < 13-1e-8) return false;
  }
  return true;
}

function route(row, builds, target) {
  const hp = row.subs.find(s=>s.type===HP);
  const remaining = 5-row.enhance/3;
  // Try at most three speculative HP rolls from +0. Once a roll has actually
  // landed it no longer consumes this allowance. A +12 item has one roll left.
  const maxHits = Math.min(3,remaining);
  for (let hits = 0; hits <= maxHits; hits++) {
    // The remaining rolls must have a real line to land on without increasing
    // the flat roll total to two. Crediting bonus DEF/speed is unnecessary.
    if (remaining > hits && !row.subs.some(s=>s.type!==HP && !['Attack','Health','Defense'].includes(s.type))) continue;
    const ring = piece(row,hits);
    for (const support of builds) {
      const total = score(support,ring);
      if (!total || total.hp < target.hp || total.def < target.def) continue;
      const stats = {hp:total.hp, def:total.def, spd:total.spd};
      const required = Math.max(0,Math.ceil(ring.hpPercent-(total.rawHP-target.hp)*100/BASE_HP-1e-8));
      const upgrades = h => ring.forged ? REF_PERCENT[hp.rolls+h] : 0;
      const now = row.enhance;
      const next = now === 0 ? '+3에서 생명%면 진행. 방어%면 +6 한 번 더, 다른 줄이면 중단.'
        : now === 3 ? '+6까지 생명% 1회 이상 확인. 생명%가 없으면 중단.'
        : now === 6 ? '+9까지 생명% 2회 합 +13% 이상이면 진행. 그 아래면 중단.'
        : now < 15 ? '다음 분기에서 실제 수치로 다시 계산. 깡옵 누적 2회면 투자 중단.'
        : '현재 실물 조합과 필요한 재련을 확인하고 착용 후보로 비교.';
      const finalTarget = now===15 ? '' : ' 남은 생명% 강화 '+hits+'회 경로의 '+(ring.forged?'재련 전':'완성')+' 기준 '+Math.max(0,required-upgrades(hits))+'%.';
      const ids = support.parts.map(p=>p.id);
      const reforgeIds = [...support.parts,ring].filter(p=>p.forged).map(p=>p.id);
      return {quality:now===15?'보관':'강화 시험',role:'바니걸 메이드 세실리아 · 추격2 면역2 생명 '+(row.slotId==='Helmet'?'투구':'반지'),
        reason:'SSS 기준 실물 다섯 부위 '+ids.map(id=>'#'+id).join(', ')+'와 비교. '+(hits?'생명%에 '+hits+'회 합 +'+hits*7+'%가 붙는 경우 ':'')+
          '생명 '+stats.hp.toLocaleString('ko-KR')+' · 방어 '+stats.def.toLocaleString('ko-KR')+' · 속도 '+stats.spd+
          '. 완성 목표 부옵 생명 '+required+'% 이상.'+(reforgeIds.length?' 재련 대상 '+reforgeIds.map(id=>'#'+id).join(', ')+'.':''),
        next:next+finalTarget, caseStudy:{supportIds:ids,reforgeIds,stats,target,requiredHPPercent:required,
          assumedAdditionalHPHits:hits,assumedGain:hits*7,requiredBeforeReforge:Math.max(0,required-upgrades(hits))}};
    }
  }
  return null;
}

function helmetCutoff(row,builds,target) {
  const helmet=piece(row), hpLine=row.subs.find(s=>s.type===HP);
  const remaining=5-row.enhance/3;
  let best=null, economical=null;
  for (const build of builds) {
    const total=score(build,helmet);
    if (!total || total.def<target.def) continue;
    const required=Math.max(0,Math.ceil(helmet.hpPercent+(target.hp-total.rawHP)*100/BASE_HP-1e-8));
    const refCount=build.parts.filter(p=>p.forged).length;
    const example={required,build,refCount};
    if (!best || required<best.required || (required===best.required && refCount<best.refCount)) best=example;
    const possible=hpLine.value+remaining*8+(helmet.forged?REF_PERCENT[hpLine.rolls+remaining]:0);
    if (required>possible) continue;
    if (!economical || refCount<economical.refCount || (refCount===economical.refCount && required<economical.required)) economical=example;
  }
  if (!best) return null;
  const cutoff=best.required;
  let minHits=null, gain=null;
  for (let h=0;h<=remaining;h++) {
    const need=cutoff-hpLine.value-(helmet.forged?REF_PERCENT[hpLine.rolls+h]:0);
    if (need<=8*h) {minHits=h;gain=Math.max(0,need);break;}
  }
  const ids=best.build.parts.map(p=>p.id);
  const reforgeIds=[...best.build.parts,helmet].filter(p=>p.forged).map(p=>p.id);
  const label=helmet.forged?'재련 후':'완성';
  const alt=economical && economical.required!==cutoff ? economical.required : null;
  const due=minHits===null?'남은 강화가 생명% 최대치로 전부 붙어도 부족하다.':
    '생명% '+minHits+'회라면 총 +'+gain+'% 이상 필요하다.';
  return {quality:'정리 추천',role:'바니걸 메이드 세실리아 · 면역 투구 목표 비교',
    reason:'SSS·추격2 면역2 기준. '+ids.map(id=>'#'+id).join(', ')+'와 조합해 방어 '+target.def.toLocaleString('ko-KR')+
      '를 유지하고 생명 '+target.hp.toLocaleString('ko-KR')+'에 도달하려면 투구 부옵 생명 '+label+' '+cutoff+
      '% 이상이 필요하다(추가 방어% 강화 0회 기준).'+(alt?' 재련할 부위를 줄인 조합의 기준은 '+alt+'%.':'')+' '+due,
    next:'이번 분기 강화석 투입 중단. 다른 부위가 바뀌면 새 GEAR로 다시 비교.',
    caseStudy:{supportIds:ids,reforgeIds,target,requiredHPPercent:cutoff,lessReforgeHPPercent:alt,
      minimumAdditionalHPHits:minHits,minimumTotalGainAtThoseHits:gain,
      alternateSupportIds:alt?economical.build.parts.map(p=>p.id):[]}};
}

function findCeciliaTrials(snapshot, items, config = {}) {
  const results = new Map();
  if (config.enabled===false) return results;
  const target = {hp:config.hp??28000, def:config.def??1500};
  if (![target.hp,target.def].every(n=>Number.isFinite(n)&&n>0)) return results;
  const reserved = new Set((config.reservedIds||[]).map(String));
  const grades = new Map(items.map(g=>[String(g.id),g]));
  const confirmed = witnessedReforges(snapshot.rows);
  const available = snapshot.rows.filter(row=>!reserved.has(row.id) && !row.issue && !row.completed)
    .map(row=>row.level===85 && confirmed.has(row.raw?.code)
      ? {...row,raw:{...row.raw,reforgeable:true}} : row);
  const candidates = available.filter(row=>{
    if (!canTry(row)) return false;
    if (row.slotId==='Ring') return true;
    const g=grades.get(row.id);
    return g?.qualityDecision==='정리 추천' && g.decision==='정리 추천';
  });
  if (!candidates.length) return results;
  const clean = available.filter(row=>{
    const grade = grades.get(row.id);
    return grade && row.enhance===15 && row.flatHits<2 && !grade.completed &&
      ![grade.qualityDecision,grade.naturalQualityDecision,grade.decision].includes('정리 추천');
  });
  const byId = new Map(clean.map(row=>[row.id,piece(row)]));
  const preferred = (config.supportIds||[]).map(id=>byId.get(String(id)));
  const template = preferred.length===5 && SUPPORT_SLOTS.every(s=>preferred.some(p=>p?.slot===s))
    ? preferred.reduce(append,EMPTY) : null;
  const slots=[...SUPPORT_SLOTS,'Ring'];
  const pools = new Map(slots.map(slot=>[slot,frontier(
    [...byId.values()].filter(p=>p.slot===slot).map(p=>append(EMPTY,p))).map(b=>b.parts[0])]));
  const options = new Map();
  function buildsFor(set,slot='Ring') {
    const key = slot+'/' + (REQUIRED.includes(set) ? set : 'other');
    if (!options.has(key)) options.set(key,supportsBySet(pools,set,slots.filter(s=>s!==slot)));
    return options.get(key);
  }
  // If there is already an eligible completed ring + five actual pieces
  // meeting both targets, an additional unfinished flat-main ring is surplus.
  const finishedRings = [...clean.filter(row=>row.slotId==='Ring'),...candidates.filter(row=>row.slotId==='Ring' && row.enhance===15)];
  const finished = finishedRings.some(row=>{
    const ring = byId.get(row.id) || piece(row);
    return buildsFor(ring.set).some(build=>{
      const total = score(build,ring);
      return total && total.hp >= target.hp && total.def >= target.def;
    });
  });
  for (const row of candidates) {
    if (row.slotId==='Helmet') {
      const builds=buildsFor(row.setId,'Helmet');
      const found=(!finished||row.enhance===15) && route(row,builds,target);
      if (found) results.set(row.id,found);
      else if (!finished) {
        const cutoff=helmetCutoff(row,builds,target);
        if (cutoff) results.set(row.id,cutoff);
      }
      continue;
    }
    if (finished && row.enhance<15) continue;
    let result = template && route(row,[template],target);
    if (!result) {
      result = route(row,buildsFor(row.setId),target);
    }
    if (result) results.set(row.id,result);
  }
  return results;
}

module.exports = {findCeciliaTrials};
