'use strict';
const catalog = require('./builds.json');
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

function buildRoles(heroes) {
  const codes=new Set(heroes.map(h=>h.code)), names=new Set(heroes.map(h=>h.name));
  const profiles=[...catalog,...commonBuilds].map((p,i)=>{
    const generic=!p.heroId, owned=!generic&&(codes.has(p.heroId)||names.has(p.heroName));
    const w={};
    for(const stat of [ATK,HP,DEF,CC,CD,EFF,RES,SPD]){
      if(p.primaryStats.includes(stat))w[stat]=1;
      else if(p.stats.includes(stat))w[stat]=stat===SPD?0.70:0.56;
    }
    const name=p.heroName+' · '+p.buildName+(!owned&&!generic?' (보유 미확인)':'');
    return {p,role:{name,heroId:p.heroId,profileId:'pvp-'+i,owned,generic,
      priority:owned?1:0,conditional:false,w,focusTypes:(p.concentrationPriority||[]).filter(t=>(w[t]||0)>=.85)}};
  });
  function forItem(item) {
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
    return roles.some(r=>r.owned)?roles.filter(r=>!r.generic):roles;
  }
  return {forItem,profileCount:profiles.length};
}
module.exports={buildRoles};
