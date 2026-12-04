'use strict';
// Input 1: cache from fetch-build-evidence.cjs. Input 2: public Fribbels
// data/cache/herodata.json. Optional arguments: Fribbels direct library cache
// and output path for verification.
const fs = require('node:fs');
const path = require('node:path');
const engine = path.resolve(__dirname, '../engine');
const sets = {
  acc: 'HitSet', att: 'AttackSet', chase: 'PursuitSet', coop: 'UnitySet',
  counter: 'CounterSet', cri: 'CriticalSet', cri_dmg: 'DestructionSet',
  def: 'DefenseSet', immune: 'ImmunitySet', max_hp: 'HealthSet', might: 'FervorSet',
  opener: 'WarfareSet', penetrate: 'PenetrationSet', rage: 'RageSet', res: 'ResistSet',
  revenant: 'ReversalSet', revenge: 'RevengeSet', riposte: 'RiposteSet', scar: 'InjurySet',
  shield: 'ProtectionSet', speed: 'SpeedSet', torrent: 'TorrentSet', vampire: 'LifestealSet',
  weak: 'WeakeningSet',
};
const four = new Set(['att', 'counter', 'cri_dmg', 'opener', 'rage', 'revenant',
  'revenge', 'riposte', 'scar', 'shield', 'speed', 'vampire', 'weak']);
const AP = 'AttackPercent', HP = 'HealthPercent', DEF = 'DefensePercent';
const SPD = 'Speed', CR = 'CriticalHitChancePercent', CD = 'CriticalHitDamagePercent';
const EFF = 'EffectivenessPercent', RES = 'EffectResistancePercent';
const labels = { [AP]: '공', [HP]: '생', [DEF]: '방', [SPD]: '속', [CR]: '치확',
  [CD]: '치피', [EFF]: '효적', [RES]: '효저' };
const unique = a => [...new Set(a)];

function normalizePieces(counts) {
  const rows = [];
  let total = 0;
  for (const [raw, n] of Object.entries(counts)) {
    const set = raw.replace(/^set_/, '');
    const count = Number(n);
    if (!Number.isInteger(count) || count < 0 || !Object.hasOwn(sets,set)) return [];
    total += count;
    const size = four.has(set) ? 4 : 2;
    const pieces = Math.floor(count / size) * size;
    if (pieces) rows.push({set, pieces});
  }
  return total > 6 ? [] : rows.sort((a, b) => a.set.localeCompare(b.set));
}

function activeSets(pieces) {
  const active = [];
  let total = 0;
  for (const { set, pieces: n } of pieces) {
    const size = four.has(set) ? 4 : 2;
    if (!Object.hasOwn(sets, set) || !Number.isInteger(n) || n < size || n % size) return null;
    total += n;
    for (let i = 0; i < n / size; i++) active.push(set);
  }
  if (!total || total > 6) return null;
  return { active, total };
}

function statAxes(median, baseHero, active) {
  const b = baseHero?.calculatedStatus?.lv60SixStarFullyAwakened || {};
  const skills = Object.values(baseHero?.skills || {}).flatMap(s => [s, ...(s.options || [])]);
  const hpScaling = skills.some(s => s.selfHpScaling > 0);
  const defScaling = skills.some(s => s.selfDefScaling > 0 || s.extraSelfDefScaling > 0);
  const m = median;
  const attack = m.atk >= Math.max(2470, (b.atk || 1000) * 1.72 + 525);
  const crit = m.crit >= 76 && m.cdmg >= 200;
  // Combined stats include the base hero, artifact and unavoidable flat mains.
  // Incidental HP/DEF on an attack build do not qualify as useful lines.
  const hp = m.hp >= Math.max(16100, (b.hp || 5800) * 2.1 + 2835)
    && (!attack || hpScaling || m.hp >= 21600);
  const defense = m.def >= Math.max(1390, (b.def || 600) * 1.65 + 310)
    && (!attack || defScaling || m.def >= 1790);
  const res = m.res >= 85 || (m.res >= 65 && active.includes('res'));
  const eff = m.eff >= 76 || (m.eff >= 58 && active.includes('acc'));
  const speed = m.spd >= 224 || (active.includes('speed') && m.spd >= 199);
  const primary = [], secondary = [];
  if (attack) primary.push(AP);
  if (hp) primary.push(HP);
  if (defense) primary.push(DEF);
  if (crit) primary.push(CR);
  if (m.cdmg >= 230 || (crit && m.cdmg >= 210)) primary.push(CD);
  if (speed) primary.push(SPD);
  if (eff) primary.push(EFF);
  if (res) primary.push(RES);
  if (!speed && m.spd >= 183) secondary.push(SPD);
  return { primary, secondary };
}

// These are plausible main stats inferred from the observed final build,
// not measurements of which main stat was equipped on a specific slot.
function mainCandidates(primary, secondary) {
  const has = stat => primary.includes(stat);
  const bulk = [HP, DEF].filter(has);
  const offensive = has(AP) ? [AP] : [];
  const neck = has(CD) ? [CD, ...(has(CR) ? [CR] : [])] : [...offensive, ...bulk];
  const ring = [AP, HP, DEF, EFF, RES].filter(has);
  const boots = has(SPD) ? [SPD] : [...offensive, ...bulk, ...(secondary.includes(SPD) ? [SPD] : [])];
  return { Necklace: neck, Ring: ring, Boots: boots };
}

// Fallbacks require an individually reviewed mechanic. They remain outside
// automatic investment even when the account owns the hero.
const fallback = {
  c3005: { name: '도발·방어력 보호막', sets: ['speed','def'], primary: [DEF, SPD, EFF],
    secondary: [HP], reason: '도발을 걸고 자신의 방어력에 비례하는 보호막을 부여한다.' },
  c3035: { name: '단일 누적 공격', sets: ['cri_dmg','cri'], primary: [AP, CR, CD],
    secondary: [SPD], reason: '공격을 반복해 공격력 중첩을 쌓고 적 최대 생명력에 비례하는 단일 피해를 준다.' },
  c5002: { name: '생명력 회복·투지 지원', sets: ['max_hp','immune'], primary: [HP, DEF], secondary: [SPD],
    reason: '최대 생명력으로 아군 회복량을 확보하고 아군이 피해를 받으며 쌓은 투지를 활용한다.',
    source: 'https://store.steampowered.com/news/app/5019180/view/694277726961403298?l=koreana' },
  m0063: { name: '밴시 단일 딜', sets: ['rage','cri'], primary: [AP, CR, CD], secondary: [],
    reason: '단일 관통 공격으로 밴시 마무리를 맡기는 기존 활용 사례. 분노는 디버프를 유지할 때 적용한다.',
    source: 'https://www.youtube.com/watch?v=T380FS6U_pc' },
  m0171: { name: '아군 회피 버프', sets: ['speed'], primary: [SPD], secondary: [HP],
    reason: '아군에게 먼저 회피 버프를 부여하는 지원형으로 속도를 우선한다. 나머지 두 부위는 자유.',
    source: 'https://www.youtube.com/watch?v=Uedqr9gnw6M' },
};

function fallbackProfile(hero, asOf, record) {
  const f = fallback[hero.id];
  if (!f) return [];
  const main = mainCandidates(f.primary, f.secondary);
  if (hero.id === 'm0171') {
    main.Necklace = [HP];
    main.Ring = [HP];
  }
  const rta = record?.rta.find(r => r.count >= 5 && r.sets.length &&
    r.sets.every(key => Object.hasOwn(sets, key)));
  const used = rta?.sets || f.sets;
  return [{
    heroId: hero.id, heroName: hero.name, buildName: f.name + ' · 스킬 참고형',
    sets: unique(used.map(key => sets[key])), stats: [...f.primary, ...f.secondary],
    primaryStats: f.primary, concentrationPriority: [], main,
    conditionalMain: { Necklace: [], Ring: [], Boots: [] },
    evidence: { kind: 'skill', trialEligible: false, reason: f.reason, rtaVerified: false,
      source: f.source || 'https://epic7coach.com/api/heroes/' + hero.id + '/public-detail',
      matchSource: rta ? 'https://epic7coach.com/api/heroes/' + hero.id + '/build-summary' : null,
      rtaAvailable: Boolean(record?.periodEnd), rtaPeriodEnd: record?.periodEnd || null,
      sampleCount: 0, rtaCount: rta?.count || 0, rtaUseRate: rta?.use_rate ?? null, median: {}, asOf },
  }];
}

function profilesFor(hero, record, baseHero) {
  if (!record || record.id !== hero.id) return [];
  const rtaBySets = new Map(record.rta.map(r => [[...r.sets].sort().join('+'), r]));
  const candidates = [];
  for (const p of record.profiles) {
    const combo = activeSets(p.sets);
    if (!combo || !Number.isSafeInteger(p.count) || p.count <= 0) continue;
    if (!['atk','hp','def','spd','crit','cdmg','eff','res'].every(k => Number.isFinite(p.median[k]))) continue;
    const { active, total } = combo;
    const { primary, secondary } = statAxes(p.median, baseHero, active);
    if (!primary.length) continue;
    const evidence = rtaBySets.get([...active].sort().join('+'));
    const rtaCount = evidence?.count || 0;
    const trialEligible = total === 6 && p.count >= 30 && rtaCount >= 30
      && evidence.use_rate >= 0.05 && primary.length >= 2;
    candidates.push({ p, active, primary, secondary, rtaCount, rtaUseRate: evidence?.use_rate ?? null, trialEligible });
  }
  candidates.sort((a, b) => Number(b.trialEligible) - Number(a.trialEligible)
    || (a.trialEligible ? b.rtaCount - a.rtaCount : 0) || b.p.count - a.p.count);
  const chosen = candidates[0];
  if (!chosen) return [];
  const { p, active, primary, secondary, rtaCount, rtaUseRate, trialEligible } = chosen;
  const api = 'https://epic7coach.com/api/heroes/' + hero.id;
  return [{
    heroId: hero.id, heroName: hero.name,
    buildName: primary.map(k => labels[k]).join('·') + (trialEligible ? ' 실레나 관측형' : ' 업로드 참고형'),
    sets: unique(active.map(s => sets[s])), stats: [...primary, ...secondary], primaryStats: primary,
    concentrationPriority: trialEligible ? primary.filter(s => s !== SPD) : [],
    main: mainCandidates(primary, secondary),
    conditionalMain: { Necklace: [], Ring: [], Boots: [] },
    evidence: { kind: 'observed', trialEligible, rtaVerified: trialEligible, source: record.source || api + '/target-stats',
      matchSource: record.periodEnd ? api + '/build-summary' : null, sampleCount: p.count, rtaCount, rtaUseRate,
      median: p.median, setPieces: p.sets, asOf: record.fetched,
      rtaAvailable: Boolean(record.periodEnd), rtaPeriodEnd: record.periodEnd },
  }];
}

function generate(directory, baseFile, libraryDirectory, output = path.join(engine, 'extra-builds.json')) {
  if (!directory || !baseFile) throw Error('Pass the public cache directory and Fribbels hero data.');
  const read = file => JSON.parse(fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, ''));
  const index = read(path.join(engine, 'hero-index.json'));
  const existing = new Set(read(path.join(engine, 'builds.json')).map(r => r.heroId));
  const bases = new Map(Object.values(read(baseFile)).map(h => [h.code, h]));
  const rows = [];
  for (const hero of index.heroes) {
    const coachFile = path.join(directory, hero.id + '.json');
    const libraryFile = libraryDirectory && path.join(libraryDirectory, hero.id + '.json');
    const coach = fs.existsSync(coachFile) ? read(coachFile) : null;
    const library = libraryFile && fs.existsSync(libraryFile) ? read(libraryFile) : null;
    const record = !coach?.profiles.length && library?.profiles.length
      ? { ...library, rta: coach?.rta || [], periodEnd: coach?.periodEnd || null } : coach;
    if (!coach && !library && /^c\d+$/.test(hero.id)) throw Error(hero.id + ' has no checked public source.');
    const observed = profilesFor(hero, record, bases.get(hero.id));
    if (existing.has(hero.id)) {
      for (const profile of observed) {
        profile.evidence.catalogOnly = true;
        profile.evidence.trialEligible = false;
        rows.push(profile);
      }
    } else {
      const recommendations = observed.length ? observed : fallbackProfile(hero, record?.fetched || index.asOf, record);
      if (!recommendations.length) throw Error('No evidence-backed profile for ' + hero.id + ' ' + hero.name);
      rows.push(...recommendations);
    }
  }
  fs.writeFileSync(output, JSON.stringify(rows, null, 2) + '\n');
  console.log('공개 통계 영웅 ' + rows.length + '명, 최근 동일 세트 실레나 검증 '
    + rows.filter(r => r.evidence.trialEligible).length + '명.');
}

module.exports = { activeSets, normalizePieces, statAxes, mainCandidates, profilesFor, fallbackProfile, generate };
if (require.main === module) generate(...process.argv.slice(2));
