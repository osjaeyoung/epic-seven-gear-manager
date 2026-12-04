'use strict';

const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');

const slots = {Weapon:'무기', Helmet:'투구', Armor:'갑옷', Necklace:'목걸이', Ring:'반지', Boots:'신발'};
const sets = {AttackSet:'공격', DefenseSet:'방어', HealthSet:'체력', SpeedSet:'속도', CriticalSet:'치명',
  HitSet:'적중', ResistSet:'저항', DestructionSet:'파멸', LifestealSet:'흡혈', CounterSet:'반격',
  UnitySet:'협공', ImmunitySet:'면역', RageSet:'분노', PenetrationSet:'관통', RevengeSet:'복수',
  InjurySet:'상처', ProtectionSet:'수호', TorrentSet:'격류', ReversalSet:'역습', RiposteSet:'응수',
  WarfareSet:'개전', PursuitSet:'추격', FervorSet:'혼신', WeakeningSet:'약화'};
const stats = {Attack:'공격력', AttackPercent:'공격력%', Defense:'방어력', DefensePercent:'방어력%',
  Health:'생명력', HealthPercent:'생명력%', EffectivenessPercent:'효과적중%', EffectResistancePercent:'효과저항%',
  CriticalHitChancePercent:'치명확률%', CriticalHitDamagePercent:'치명피해%', Speed:'속도'};
const opTypes = {att:'Attack', att_rate:'AttackPercent', def:'Defense', def_rate:'DefensePercent',
  max_hp:'Health', max_hp_rate:'HealthPercent', acc:'EffectivenessPercent', res:'EffectResistancePercent',
  cri:'CriticalHitChancePercent', cri_dmg:'CriticalHitDamagePercent', speed:'Speed'};
const flats = new Set(['Attack','Defense','Health']);
const reveals = {Epic:[],Heroic:[12],Rare:[9,12],Good:[6,9,12],Normal:[3,6,9,12]};

function verifiedSubs(raw, errors) {
  const events = new Map();
  if (!Array.isArray(raw.op)) errors.push('부옵 발생 이력이 없는 내보내기 형식');
  for (const entry of (Array.isArray(raw.op) ? raw.op.slice(1) : [])) {
    if (!Array.isArray(entry)) {errors.push('알 수 없는 부옵 이력'); continue;}
    const [key, delta, operation] = entry;
    const type = opTypes[key];
    if (!type || !Number.isFinite(delta)) {
      errors.push('알 수 없는 부옵 이력');
      continue;
    }
    const event = events.get(type) || {value:0, rolls:0, modified:false};
    event.value += delta * (type.endsWith('Percent') ? 100 : 1);
    if (operation !== 'u' && operation !== 'c') event.rolls++;
    if (operation === 'c') event.modified = true;
    events.set(type,event);
  }
  const result = raw.substats.map(stat => {
    const event = events.get(stat.type);
    const verified = Boolean(event && event.rolls === stat.rolls && Math.abs(event.value-stat.value) < 0.00001
      && event.modified === Boolean(stat.modified));
    if (!verified) errors.push((stats[stat.type]||stat.type)+' 원본 부옵 이력 불일치');
    return {type:stat.type, name:stats[stat.type]||stat.type, value:stat.value, rolls:stat.rolls,
      modified:Boolean(stat.modified), hits:verified ? stat.rolls-1 : null, verified};
  });
  if (events.size !== result.length) errors.push('부옵 이력 행 수 불일치');
  return result;
}

function loadSnapshot(file,context) {
  const bytes = fs.readFileSync(file);
  const sha256 = crypto.createHash('sha256').update(bytes).digest('hex');
  const document=JSON.parse(bytes.toString('utf8').replace(/^\uFEFF/,''));
  if (!Array.isArray(document.items)) throw Error('items 배열을 포함한 Fribbels GEAR 파일이 필요합니다.');
  if(context.sourceSha256!==sha256)throw Error('판정 중 GEAR 원본이 변경됐습니다. 다시 판정하세요.');
  const items=document.items, heroes=Array.isArray(document.heroes)?document.heroes:[];
  const completed=new Set(context.completedIds);
  const byHero=new Map();
  for(const hero of heroes){
    for(const id of [hero.ingameId,hero.id]) if(id!=null)byHero.set(String(id),hero);
  }
  // Fribbels uses literal "undefined" for an empty ingameEquippedId.
  // Match the cleanup engine's _present() for all equipment/protection flags.
  const isMarked=v=>v!=null && !['','0','false','none','null','undefined'].includes(String(v).trim().toLowerCase());
  const seen = new Set();
  const rows = items.map(raw=>{
    const validId=v=>typeof v==='string' ? v.trim()&&!['undefined','null','none'].includes(v.toLowerCase()) : Number.isSafeInteger(v)&&v>0;
    const sourceId=[raw.ingameId,raw.id].find(validId);
    const id = String(sourceId);
    if (seen.has(id) || sourceId==null) throw Error('장비 ID 중복 또는 누락 '+id);
    seen.add(id);
    const errors = [];
    if (!Number.isInteger(raw.level) || raw.level <= 0) errors.push('장비 레벨을 확인할 수 없습니다');
    const subs = verifiedSubs(raw,errors);
    const slot = slots[raw.gear], set = sets[raw.set];
    const stage = Math.floor(raw.enhance/3)*3, extra = reveals[raw.rank];
    if (!set || !slot || !stats[raw.main.type] || !extra) errors.push('알 수 없는 장비 형식');
    if (extra && subs.reduce((n,s)=>n+s.rolls,0) !== 4-extra.length +stage/3) errors.push('총 부옵 발생 횟수 불일치');
    const mainSpeed = raw.gear==='Boots' && raw.main.type==='Speed';
    const line = subs.find(s=>s.type==='Speed');
    const remaining = 5-stage/3 - (extra||[]).filter(point=>point>stage).length;
    const uncertainReforge = raw.level===85 && /^eus6/.test(raw.code||'') && raw.set==='LifestealSet' && (!raw.name || raw.name==='Unknown');
    const reforgeable = raw.level===85 && !uncertainReforge && !/gaveleet/i.test(raw.name||'') && raw.reforgeable!==false;
    const bonus = line && line.verified ? [0,1,2,3,4,4][Math.min(5,line.hits+remaining)] : 0;
    const preReforgeCeiling = line ? line.value+remaining*4 : null;
    const speedCeiling = line ? preReforgeCeiling + (reforgeable ? bonus : 0) : null;
    const conditionalSpeedCeiling = uncertainReforge && line ? preReforgeCeiling + bonus : null;
    const equippedId = [raw.p,raw.ingameEquippedId,raw.equippedById,raw.equippedId].find(isMarked);
    const hero = byHero.get(String(equippedId));
    const equipped = hero?.name || (equippedId ? '장착 영웅 '+equippedId : isMarked(raw.equipped) ? '착용 중' : null);
    const storage = isMarked(raw.storage);
    const speedKnown = !mainSpeed || stage===15;
    return {raw, id, level:raw.level, rank:raw.rank, enhance:stage, set:set||'미지원 세트', slot:slot||'미지원 부위',
      setId:raw.set, slotId:raw.gear, main:{type:raw.main.type,name:stats[raw.main.type],
        value:stage===15 ? raw.main.value : null, exportedValue:raw.main.value}, subs,
      speed:mainSpeed ? (speedKnown ? raw.main.value : 0) : (line?.value || 0), speedKnown, speedCeiling,
      conditionalSpeedCeiling, speedProtected:mainSpeed || speedCeiling>=20 || conditionalSpeedCeiling>=20,
      uncertainReforge, reforgeable, flatHits:subs.reduce((n,s)=>n+(flats.has(s.type)&&!s.modified&&s.verified ? s.hits : 0),0),
      location:equipped?'착용 중':storage?'보관함':'미착용', equipped, equippedHero:hero, equippedId:equippedId ? String(equippedId) : null,
      locked:[raw.l,raw.locked,raw.lockedInScanner].some(isMarked), otherworld:[raw.code,raw.mainStatId].some(c=>/(?:^|_)chaos(?:_|$)/i.test(c||'')),
      completed:completed.has(id), storage, storageKnown:typeof raw.storage==='boolean',
      plannedFor:null, issue:errors.length?errors.join(' · '):null};
  });
  const mtime = fs.statSync(file).mtime;
  const mtimeKst = new Date(mtime.getTime()+9*3600000).toISOString().slice(0,19).replace('T',' ')+' KST';
  return {source:{path:path.resolve(file),sha256,items:rows.length,mtimeKst,heroRecords:heroes.length,bytes:bytes.length},
    heroes,rows,history:{matchedCompleted:rows.filter(x=>x.completed).length}};
}

module.exports = {loadSnapshot, reveals, sets};
