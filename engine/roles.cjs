'use strict';
const catalog = require('./builds.json');
const extraBuilds = require('./extra-builds.json');
const heroIndex = require('./hero-index.json');
const {sets:setNames} = require('./source.cjs');
const HP='HealthPercent', DEF='DefensePercent', ATK='AttackPercent', CC='CriticalHitChancePercent',
  CD='CriticalHitDamagePercent', EFF='EffectivenessPercent', RES='EffectResistancePercent', SPD='Speed';
const right=new Set(['Necklace','Ring','Boots']);
const defensive=['DefenseSet','HealthSet','SpeedSet','CounterSet','ImmunitySet','ResistSet','ProtectionSet','InjurySet','RevengeSet','FervorSet','RiposteSet'];
const offensive=['AttackSet','SpeedSet','CriticalSet','DestructionSet','LifestealSet','CounterSet','UnitySet','ImmunitySet','RageSet','PenetrationSet','TorrentSet','RevengeSet','WarfareSet','PursuitSet','FervorSet','InjurySet','RiposteSet','ReversalSet'];
function common(name,sets,primary,secondary,neck,ring,boots) {
  return {heroId:null, heroName:'공통 PvP',buildName:name,sets,primaryStats:primary,stats:[...primary,...secondary],
    main:{Necklace:neck,Ring:ring,Boots:boots},concentrationPriority:primary};
}
const commonBuilds=[
  common('공격력 치명 딜러',offensive,[ATK,CC,CD],[SPD,HP], [CD,CC,ATK],[ATK],[ATK,SPD]),
  common('생명력 치명 딜러',[...defensive,'DestructionSet','PenetrationSet','CriticalSet','WarfareSet','LifestealSet'],[HP,CC,CD],[DEF,SPD],[CD,CC,HP],[HP],[SPD,HP]),
  common('방어력 치명 딜러',[...defensive,'DestructionSet','PenetrationSet','CriticalSet','LifestealSet'],[DEF,CC,CD],[HP,SPD],[CD,CC,DEF],[DEF],[SPD,DEF]),
  common('저항 생존 지원',defensive,[RES,HP,DEF],[SPD],[HP,DEF],[HP,DEF,RES],[HP,DEF,SPD]),
  common('적중 제어 지원',['HitSet','SpeedSet','ImmunitySet','WeakeningSet','PursuitSet','HealthSet','DefenseSet','WarfareSet','ReversalSet'],[EFF,SPD],[HP,DEF],[HP,DEF],[EFF,HP,DEF],[SPD])
];

function buildRoles(heroes, excludedFutureIds=[]) {
  const byId=new Map(heroIndex.heroes.map(h=>[h.id,h]));
  const normalize=name=>String(name||'').normalize('NFKC').trim().toLowerCase().replace(/\s+/g,' ');
  const aliases=new Map();
  for(const h of byId.values()) {
    for(const name of [h.name,h.en,...(h.aliases||[])].filter(Boolean).map(normalize)) {
      aliases.set(name,aliases.has(name)&&aliases.get(name)!==h.id?null:h.id);
    }
  }
  const findHero=h=>byId.get(h.code)||byId.get(aliases.get(normalize(h.name)));
  const codes=new Set(), unknown=new Set();
  for(const h of heroes.filter(Boolean)){
    const hero=findHero(h);
    if(hero)codes.add(hero.id);
    else if(h.code||h.name)unknown.add(h.code||h.name);
  }
  if(!Array.isArray(excludedFutureIds)||excludedFutureIds.some(id=>!byId.has(id)))throw Error('개인 영웅 목표의 excludedFutureHeroIds에는 도감에 있는 영웅 코드를 입력하세요.');
  const excluded=new Set(excludedFutureIds.filter(id=>!codes.has(id)));
  const directory=new Map(heroIndex.heroes.map(h=>[h.id,{id:h.id,name:h.name,en:h.en,owned:codes.has(h.id),futureExcluded:excluded.has(h.id),builds:[]}]));
  const profiles=[...catalog,...commonBuilds,...extraBuilds].map((p,i)=>{
    const generic=!p.heroId, owned=codes.has(p.heroId);
    const w={};
    for(const stat of [ATK,HP,DEF,CC,CD,EFF,RES,SPD]){
      if(p.primaryStats.includes(stat))w[stat]=1;
      else if(p.stats.includes(stat))w[stat]=stat===SPD?0.70:0.56;
    }
    const evidence=p.evidence;
    const basis=evidence?.kind||'curated';
    const trialEligible=evidence?evidence.trialEligible===true:true;
    const name=p.heroName+' · '+p.buildName+(!owned&&!generic?' (보유 미확인)':'');
    if(!generic)directory.get(p.heroId).builds.push({
      name:p.buildName,sets:p.sets.map(set=>setNames[set]||set),primary:p.primaryStats,
      secondary:Object.keys(w).filter(stat=>!p.primaryStats.includes(stat)),main:p.main,conditionalMain:p.conditionalMain,
      basis,trialEligible,catalogOnly:evidence?.catalogOnly===true,sampleCount:evidence?.sampleCount,rtaCount:evidence?.rtaCount,rtaAvailable:evidence?.rtaAvailable,
      median:evidence?.median,source:evidence?.source,matchSource:evidence?.matchSource,asOf:evidence?.asOf,reason:evidence?.reason,
      pieces:evidence?.setPieces?.length===p.sets.length?evidence.setPieces.map(part=>part.pieces):undefined
    });
    return {p,role:{name,heroId:p.heroId,profileId:'pvp-'+i,owned,generic,
      basis,trialEligible,priority:owned?1:0,conditional:false,w,focusTypes:(p.concentrationPriority||[]).filter(t=>(w[t]||0)>=.85)}};
  }).filter(({p})=>!p.evidence?.catalogOnly&&!excluded.has(p.heroId));
  const matches=new Map();
  function forItem(item) {
    const key=[item.set,item.gear,item.main.type,item.level].join('|');
    if(matches.has(key))return matches.get(key);
    const roles=[];
    for(const {p,role} of profiles){
      if(!p.sets.includes(item.set)||p.allowedSlots&&!p.allowedSlots.includes(item.gear)||p.allowedLevels&&!p.allowedLevels.includes(item.level))continue;
      const primary=!right.has(item.gear)||p.main[item.gear]?.includes(item.main.type);
      if(!primary && !p.conditionalMain?.[item.gear]?.includes(item.main.type))continue;
      const setStat=item.set==='CriticalSet'?CC:item.set==='HitSet'?EFF:null;
      if(setStat && !role.w[setStat])continue;
      roles.push(!primary||/예비|소수 대안/.test(p.buildName)||setStat&&role.w[setStat]<.85
        ? {...role,conditional:true}:role);
    }
    const result=roles.some(r=>r.owned&&r.trialEligible)?roles.filter(r=>!r.generic):roles;
    matches.set(key,result);
    return result;
  }
  return {forItem,findHero,profileCount:profiles.length,heroes:[...directory.values()],unrecognized:[...unknown]};
}
module.exports={buildRoles};
