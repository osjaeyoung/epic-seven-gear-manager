const reportIds = new Map(RECORDS.map(r => [r.id,r]));
let cmdCompleted = new Set();
let cmdReading = false, cmdVerified = false;
function isDone(id){return cmdCompleted.has(id) || reviewed.has(id);}
function loadCmdCompleted(){
  if(cmdReading || document.hidden) return;
  cmdReading=true;
  const sourceSha=DATA.summary.sourceSha256;
  const script=document.createElement('script');
  const address=new URL(DISK_MODE?'/completed/'+sourceSha+'.js':DATA.assets.completionScript,document.baseURI);
  address.searchParams.set('v',String(Date.now()));
  window.gearCleanupCompleted=undefined;
  function finish(){script.remove();cmdReading=false;}
  function unavailable(){
    $('cmdSync').textContent=cmdVerified?'장비정리 기록 갱신 대기 · 마지막 확인 '+fmt(cmdCompleted.size)+'개':'장비정리 처리 기록을 불러올 수 없습니다.';
    finish();
  }
  script.onerror=unavailable;
  script.onload=()=>{
    const snapshot=window.gearCleanupCompleted;
    if(snapshot?.sourceSha!==sourceSha || !Array.isArray(snapshot.ids)) {unavailable();return;}
    const next=new Set(snapshot.ids.map(String).filter(id=>reportIds.has(id)));
    const changed=next.size!==cmdCompleted.size || [...next].some(id=>!cmdCompleted.has(id));
    cmdVerified=true;
    cmdCompleted=next;
    $('cmdSync').textContent='장비정리 처리완료 '+fmt(next.size)+'개 · 자동 갱신';
    finish();
    if(changed)render();
  };
  script.src=address.href;
  document.head.appendChild(script);
}
function reportDay(){return DATA.summary.reportDate;}
function bulkNotes(){return DATA.notes;}
function renderPolicy(){
  $('reportDate').textContent=reportDay();
  $('scopeCount').textContent='전체 장비 '+fmt(RECORDS.length)+'개';
  const s=DATA.summary;
  const selection=s.inventoryAutoSelectable==null?'':' (자동선택 가능 '+fmt(s.inventoryAutoSelectable)+'개, 수동 확인 '+fmt(s.inventoryManualReview)+'개)';
  $('scopeNote').textContent='인벤 정리 후보 '+fmt(s.inventorySellTargets)+'개'+selection+' · 보관함 정리 후보 '+fmt(s.storageDiscardCandidates)+'개 · 이계 수동 '+fmt(s.manualChaosItems)+'개';
  $('policyNotes').innerHTML=bulkNotes().map(t=>'<li>'+esc(t)+'</li>').join('');
  $('sourceSummary').textContent='gear.txt · '+reportDay()+' · SHA-256 '+DATA.summary.sourceSha256;
}
function kv(label,value){return '<div class="kv"><span>'+esc(label)+'</span> <strong>'+esc(value)+'</strong></div>';}
function speedProtectionNote(r){
  if(!r.speedProtected)return '';
  return r.speedProtection==='main'?'속도 보호 · 속도 주옵 신발':'속도 보호 · 현재 '+r.speed+' / 강화·재련 후 최대 '+r.speedMax;
}
function additionalFutureUse(r){
  const fit=r.futureFit;
  if(!fit||r.qualityBasis==='future_reserve')return '';
  return ['미보유 영웅 후보',fit.heroName,fit.buildName,fit.reason].filter(Boolean).join(' · ');
}
function gearText(r){
  const branches=(r.next||[]).map(x=>'+'+x.stage+' 분기 · '+x.text);
  return [r.findLabel+' · ID '+r.id,r.category+' · '+r.location+(r.heroName?' · '+r.heroName:''),r.build,r.reason,additionalFutureUse(r),speedProtectionNote(r),r.manualNote,...branches].filter(Boolean).join('\n');
}
function mainDisplay(r){
  const main=r.mainStat, type=MAIN_NAMES[r.mainKey]||r.mainKey;
  if(main.currentValue==null)return type;
  return type+' '+fmt(main.currentValue)+(main.type.endsWith('Percent')?'%':'');
}
function actionStatus(r){return cmdCompleted.has(r.id)?'장비정리 처리완료':reviewed.has(r.id)?'HTML 처리완료':'처리 표시';}
function card(r){
  const checked=isDone(r.id);
  const futureUse=additionalFutureUse(r);
  const futureLine=futureUse?'<p class="reason">'+esc(futureUse)+'</p>':'';
  const stats=r.originalSubstats.map(s=>'<div class="stat"><span class="stat-name">'+esc(statName(s))+'</span><b>'+esc(statValue(s))+'</b></div>').join('');
  const branch=r.next?.length?'<div class="reason"><b>다음 +'+r.next[0].stage+' 분기</b><br>'+r.next.map(x=>esc(x.text)).join('<br>')+'</div>':'';
  return '<article class="gear-card" data-id="'+esc(r.id)+'" style="--tone:'+tone(r.category)+'"><div class="card-body"><div class="card-top"><span class="status-label"><i class="dot"></i>'+esc(r.category)+'</span><label class="review-check"><input type="checkbox" data-review="'+esc(r.id)+'" '+(checked?'checked ':'')+(cmdCompleted.has(r.id)?'disabled ':'')+'>'+actionStatus(r)+'</label></div><h3 class="gear-title">'+esc(r.setKo+' 세트 · '+r.slotKo)+'</h3><div class="gear-meta">'+esc([r.rankKo,'Lv.'+r.level,r.enhanceBucket,r.location,r.heroName,r.locked?'잠금':'',speedProtectionNote(r)].filter(Boolean).join(' · '))+'</div><div class="main-stat">주옵 <b>'+esc(mainDisplay(r))+'</b></div>'+sortValues(r)+'<div class="stat-grid">'+stats+'</div><div class="reason"><b>'+esc(r.bulkCategory)+'</b> · '+esc(r.reason)+'</div>'+futureLine+(r.manualNote?'<p class="reason">'+esc(r.manualNote)+'</p>':'')+branch+'</div><div class="card-footer"><small>'+esc(r.build||r.findLabel)+'</small><button class="detail-button" data-detail="'+esc(r.id)+'">상세 보기</button></div></article>';
}
function openDetail(id){
  const r=reportIds.get(id);if(!r)return;
  $('dialogEyebrow').textContent=r.category+' · ID '+r.id;
  $('dialogTitle').textContent=r.setKo+' 세트 · '+r.slotKo;
  $('dialogSubtitle').textContent=[r.rankKo,'Lv.'+r.level,r.enhanceBucket,r.location,r.heroName,speedProtectionNote(r),actionStatus(r)].filter(Boolean).join(' · ');
  const main=r.mainStat;
  const futureUse=additionalFutureUse(r);
  const statrow=r.originalSubstats.map(s=>'<tr><td>'+esc(statName(s))+'</td><td>'+esc(statValue(s))+'</td><td>'+esc(s.hits==null?'미확인':s.hits+'회')+(s.modified?' · 변환':'')+'</td><td>'+esc(s.reforged==null?'—':statValue({type:s.type,value:s.reforged}))+'</td></tr>').join('');
  const branch=(r.next||[]).map(x=>'<li>+'+esc(x.stage)+' · '+esc(x.text)+'</li>').join('');
  $('dialogBody').innerHTML='<h3>'+esc(r.qualityStatus)+' · '+esc(r.bulkCategory)+'</h3><p>'+esc(r.reason)+'</p>'+(futureUse?'<p>'+esc(futureUse)+'</p>':'')+(r.manualNote?'<p>'+esc(r.manualNote)+'</p>':'')+'<div class="detail-kv">'+kv('주옵',mainDisplay(r))+kv('기록된 주옵',statValue({type:main.type,value:main.importedValue}))+kv('90제 +15 주옵',main.atLevel90Plus15==null?'해당 없음':statValue({type:main.type,value:main.atLevel90Plus15}))+kv('깡옵 추가 강화',r.flatHits+'회')+'</div>'+(main.currentValue==null?'<p class="detail-caption">미완성 장비의 기록된 주옵은 +15 기준일 수 있습니다.</p>':'')+'<table class="detail-stats"><thead><tr><th>부옵</th><th>현재</th><th>추가 강화</th><th>기록된 롤 재련값</th></tr></thead><tbody>'+statrow+'</tbody></table><div class="detail-kv">'+kv('목표 빌드',r.build||'—')+kv('빌드 적합 점수',r.score??'—')+kv('보관선 / 투자 목표',r.floorScore+' / '+r.targetScore)+kv('장비 점수',r.gearScore??'미확인')+kv('변환 후보',r.modification||'—')+'</div>'+(branch?'<h3>다음 강화 분기</h3><ul>'+branch+'</ul>':'')+gameSortDetail(r)+'<button class="detail-button" id="copyGear">장비 정보 복사</button>';
  $('copyGear').onclick=()=>copyText(gearText(r));
  $('detail').showModal();
}
