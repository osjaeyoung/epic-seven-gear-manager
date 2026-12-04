'use strict';

const fs = require('node:fs');
const path = require('node:path');
const {pathToFileURL} = require('node:url');



const ranks = {Epic:'전설', Heroic:'영웅', Rare:'희귀', Good:'고급', Normal:'일반'};
const caps90 = {Attack:525, Defense:310, Health:2835, Speed:45, CriticalHitChancePercent:60,
  CriticalHitDamagePercent:70, AttackPercent:65, DefensePercent:65, HealthPercent:65,
  EffectivenessPercent:65, EffectResistancePercent:65};

function assetAddress(destination, file) {
  const relative = path.relative(destination, file);
  return path.isAbsolute(relative) ? pathToFileURL(file).href : relative.split(path.sep).map(encodeURIComponent).join('/');
}

function projectedSubstat(row, stat) {
  if (!row.reforgeable || stat.hits == null) return null;
  const n = stat.hits;
  let bonus;
  if (stat.type === 'Speed') bonus = [0,1,2,3,4,4][n];
  else if (stat.type === 'CriticalHitDamagePercent') bonus = [1,2,3,4,6,7][n];
  else if (stat.type === 'CriticalHitChancePercent') bonus = n+1;
  else if (stat.type.endsWith('Percent')) bonus = [1,3,4,5,7,8][n];
  else bonus = {Attack:11, Defense:9, Health:56}[stat.type]*(n+1);
  return Number.isFinite(bonus) ? stat.value+bonus : null;
}

function category(item, excludedIds) {
  const mainCategory = {'교체 후보':'교체 후 정리','속도 보호':'보관','잠금 유지':'보관',
    '미보유 영웅용 보관':'보관','원본 확인':'원본 이력 확인'}[item.decision] || item.decision;
  if (item.otherworld) return mainCategory === '강화 시험' ? '이계 강화 추천' : '이계 '+mainCategory;
  if (mainCategory === '정리 추천' && item.storage) return '보관함 정리';
  if (excludedIds.has(item.id)) return '인벤 수동 확인';
  return mainCategory;
}

function convertRecord(item, row, sourceIndex, excludedIds) {
  const gem = item.conversion;
  const gemText = gem && [gem.fromName+' '+gem.fromValue+(gem.fromType.endsWith('Percent')?'%':'')+' → '+gem.toName+' '+gem.valueLabel,
    gem.gemGrade+' 변환석', '원래 줄 추가 강화 '+gem.sourceHits+'회', gem.when, gem.hero].join(' · ');
  const group = category(item, excludedIds);
  const notes = [];
  if (group === '인벤 수동 확인') notes.push('화면에서 같은 장비를 구별하기 어려워 장비정리 자동선택 제외.');
  if (item.otherworld) notes.push('이계 장비 · 품질 판정 '+item.qualityDecision+' · 직접 처리.');
  if (gemText) notes.push('변환 후보 '+gemText+'.');
  const atBranch = item.enhance < 15 && item.decision === '강화 시험';
  if (item.next && !atBranch) notes.push(item.next);
  const bulk = item.decision === '속도 보호' ? '속도 최우선 보호' : item.plannedFor ? '기존 배분 유지' :
    gem?.changesQuality ? '유효 변환 전제' : gem ? '선택 변환 후보' : item.decision;
  return {
    id:item.id, category:group, bulkCategory:bulk, qualityStatus:item.qualityDecision,
    setKo:item.set, slot:row.raw.gear, slotKo:item.slot, rankKo:ranks[item.rank] || item.rank,
    level:item.level, stage:item.enhance, enhanceBucket:'+'+item.enhance+(item.enhance===15?'':' 구간'),
    mainKey:row.main.name, mainStat:{type:item.main.type, currentValue:item.main.currentValue,
      importedValue:item.main.exportedValue, atLevel90Plus15:row.reforgeable ? caps90[item.main.type] : null},
    originalSubstats:row.subs.map(s=>({type:s.type, key:s.name, value:s.value, hits:s.hits,
      modified:s.modified, reforged:projectedSubstat(row,s)})),
    gameSort:{code:row.raw.code, enhancementExp:row.raw.e, sourceIndex},
    speed:item.speed, speedProtected:item.speedProtected,
    speedProtection:item.speedProtected ? (item.main.type==='Speed'?'main':'substat') : null,
    speedMax:item.conditionalSpeedCeiling ?? item.speedCeiling,
    flatHits:item.flatHits, heroName:item.equipped||'', equipped:Boolean(item.equipped), locked:item.locked,
    storage:item.storage, location:item.location, completed:item.completed,
    build:item.role, reason:item.reason, manualNote:notes.join(' '), modification:gemText,
    next:atBranch && item.next ? [{stage:Math.min(15,(Math.floor(item.enhance/3)+1)*3),text:item.next}] : [],
    score:item.fit?.currentRoleScore ?? null, targetScore:item.fit?.target ?? null,
    reforgeScore:item.fit?.roleScoreRecordedReforge ?? null,
    findLabel:[item.set+' 세트',item.slot,'Lv.'+item.level,'+'+item.enhance,'주옵 '+row.main.name].join(' / '),
  };
}

function render(report, outPath,current,context) {
  if (current.source.sha256 !== report.source.sha256) throw Error('판정 당시와 현재 GEAR의 원본 지문이 다릅니다.');
  const raw = new Map(current.rows.map((r,i)=>[r.id,{row:r,index:i}]));
  const excluded = new Set((report.cleanupImport?.excludedIds||[]).map(String));
  const records = report.items.map(item=>{
    const reference=raw.get(item.id);
    if (!reference) throw Error('판정의 장비 ID가 GEAR에 없습니다. '+item.id);
    return convertRecord(item, reference.row, reference.index, excluded);
  });
  if (new Set(records.map(r=>r.id)).size!==current.rows.length || records.length!==current.rows.length)
    throw Error('전체 장비의 표시 범위가 다릅니다.');
  const summary = {reportDate:report.summary.reportDate || new Date(Date.parse(report.generatedAt)+9*3600000).toISOString().slice(0,10),
    sourceSha256:report.source.sha256, inventorySellTargets:report.summary.directCandidates,
    inventoryAutoSelectable:report.cleanupImport?.eligibleCount ?? null, inventoryManualReview:excluded.size,
    storageDiscardCandidates:records.filter(r=>r.category==='보관함 정리' && !r.completed).length, manualChaosItems:report.summary.otherworld};
  if (report.cleanupImport && (summary.inventorySellTargets!==summary.inventoryAutoSelectable+excluded.size ||
      records.filter(r=>r.category==='인벤 수동 확인').length!==excluded.size)) throw Error('장비정리 자동선택 집계와 표시 대상이 다릅니다.');
  const assets = {completionScript:assetAddress(context.outputDir,context.completionScript),localReviewAvailable:false};
  const data={summary, assets, notes:report.criteria, heroCatalog:report.heroCatalog, policy:{version:'독립 판정 '+summary.reportDate}, records};
  const safeData=JSON.stringify(data).replace(/</g,'\\u003c');
  const frontend=fs.readFileSync(path.join(__dirname,'current-review-view.js'),'utf8')
    .replace('let cmdCompleted = new Set();','let cmdCompleted = new Set(RECORDS.filter(r=>r.completed).map(r=>r.id));')
    .replace("'장비정리 처리 기록을 불러올 수 없습니다.'","'장비정리 실시간 기록 연결 대기 · 작성 시점 '+fmt(cmdCompleted.size)+'개'")
    .replace("kv('빌드 적합 점수',r.score??'—')+kv('보관선 / 투자 목표',r.floorScore+' / '+r.targetScore)+kv('장비 점수',r.gearScore??'미확인')",
      "kv('현재 역할점수',r.score??'—')+kv('기록된 롤 재련 기준 역할점수',r.reforgeScore??'—')+kv('투자 목표',r.targetScore??'—')");
  const template=fs.readFileSync(path.join(__dirname,'current-review-template.html'),'utf8')
    .replace('<head>', '<head>\n<meta name="gear-default-view" content="enhance">')
    .replace('<title>에픽세븐 전체 장비 정리</title>', '<title>에픽세븐 전체 장비 정리 · 독립 판정</title>')
    .replace('부위 비교점수 높은 순', '독립 역할점수 높은 순')
    .replace('인벤에서 장비정리 자동선택 가능','인벤 자동선택 대상 · 기처리 포함');
  fs.writeFileSync(outPath,template.replace('__CURRENT_VIEW_SCRIPT__',()=>frontend).replace('__GEAR_DATA_JSON__',()=>safeData),'utf8');
}
module.exports={render,projectedSubstat,caps90};
