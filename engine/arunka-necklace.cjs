'use strict';

const {projectedSubstat,caps90}=require('./render_independent.cjs');
const HP='HealthPercent', DEF='DefensePercent', ER='EffectResistancePercent';
const increments={HealthPercent:7, DefensePercent:7, Defense:31, Speed:2};

// An HP-set flat-HP necklace can preserve a real Arunka build while the
// player checks its speed. Evaluate only the defensive stats in that plan.
function findArunkaReserves(snapshot,items,hero) {
  const results=new Map(), target=hero?.goals;
  if (!hero?.supportIds || !target || Object.keys(target).some(k=>!['hp','def','efr'].includes(k))) return results;
  const grades=new Map(items.map(i=>[i.id,i])), rows=new Map(snapshot.rows.map(r=>[r.id,r]));
  const support=hero.supportIds.map(id=>rows.get(id));
  if (support.length!==5 || !['Weapon','Helmet','Armor','Ring','Boots'].every(slot=>support.some(r=>r?.slotId===slot)) ||
      support.some(r=>r.issue || r.completed || r.flatHits>=2 || r.enhance!==15 || grades.get(r.id)?.qualityDecision!=='보관' || r.uncertainReforge)) return results;
  const sets={HealthSet:1}, values={};
  function add(t,n) {values[t]=(values[t]||0)+n;}
  for (const r of support) {
    sets[r.setId]=(sets[r.setId]||0)+1;
    add(r.main.type,r.reforgeable?caps90[r.main.type]:r.main.exportedValue);
    for (const s of r.subs) add(s.type,projectedSubstat(r,s)??s.value);
  }
  if (Object.entries(hero.sets).some(([s,n])=>(sets[s]||0)<n)) return results;
  const count=(set,n)=>Math.floor((sets[set]||0)/n);
  add(HP,20*count('HealthSet',2)-10*count('TorrentSet',2)+20*count('WarfareSet',4));
  add(DEF,21+20*count('DefenseSet',2)); // SSS self-imprint
  add(ER,20*count('ResistSet',2));
  for (const r of rows.values()) {
    if (r.slotId!=='Necklace' || r.setId!=='HealthSet' || r.main.type!=='Health' || r.rank!=='Epic' ||
        r.enhance>=15 || !r.speedProtected || r.issue || r.completed || r.flatHits>=2 || !r.reforgeable ||
        r.subs.length!==4 || !r.subs.every(s=>s.verified && !s.modified && Object.hasOwn(increments,s.type)) ||
        grades.get(r.id)?.qualityDecision!=='정리 추천') continue;
    const remaining=5-r.enhance/3;
    // A feasible allocation is sufficient for a reserve. Keep speculative flat rolls below two in total.
    let example;
    for (let hp=0;hp<=remaining && !example;hp++) for (let def=0;def<=remaining-hp && !example;def++) {
      for (let flat=0;flat<=Math.min(1-r.flatHits,remaining-hp-def) && !example;flat++) {
        const hits={[HP]:hp,[DEF]:def,Defense:flat,Speed:remaining-hp-def-flat};
        const s={...values};
        for (const line of r.subs) {
          const n=hits[line.type];
          s[line.type]=(s[line.type]||0)+projectedSubstat(r,{...line,hits:line.hits+n,value:line.value+n*increments[line.type]});
        }
        const stats={hp:Math.floor(6593*(1+(s[HP]||0)/100)+(s.Health||0)+caps90.Health+1e-8),
          def:Math.floor(822*(1+(s[DEF]||0)/100)+(s.Defense||0)+1e-8),efr:18+(s[ER]||0)};
        if (Object.entries(target).every(([k,n])=>stats[k]>=n)) example={stats,hits};
      }
    }
    if (example) results.set(r.id,{quality:'보관',role:hero.name+' · 체력 세트 속도 보호 예비 목걸이',
      reason:'속도 보호 대상. SSS 및 실물 다섯 부위를 기준으로 강화·재련 경로에서 생명 '+example.stats.hp+
        ' · 방어 '+example.stats.def+' · 저항 '+example.stats.efr+'에 도달하는 경우가 있다.',
      next:'속도 목적으로 확인할 때만 진행. 조장 아룬카용으로 먼저 강화할 필요는 없다.',
      caseStudy:{...example,representativeIncrements:increments,supportIds:hero.supportIds}});
  }
  return results;
}
module.exports={findArunkaReserves};
