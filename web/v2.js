/* V2 六個分頁：資料全部來自後端 /api/v2/*（唯讀）。後端沒開或資料庫未建立時顯示明確說明，不補假資料；沒有任何下單或發送按鈕。 */
(function(){
'use strict';
const $=id=>document.getElementById(id);
const esc=s=>String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const DEF='http://127.0.0.1:8765';
const base=()=>{if(window.__rtOverride)return String(window.__rtOverride).replace(/\/+$/,'');try{return(localStorage.getItem('rt_base')||DEF).replace(/\/+$/,'')}catch(e){return DEF}};
const nf=(v,d=2)=>v==null||!isFinite(v)?'—':Number(v).toLocaleString('zh-TW',{minimumFractionDigits:d,maximumFractionDigits:d});
const chip=(t,c)=>'<span class="v2-chip '+esc(c||t)+'">'+esc(t)+'</span>';
const DISC='<div class="v2-disc">V2 初始值（非沿用舊規則）・僅供研究與通知，不是投資建議；系統不會自動下單，下單介面永遠停用。缺資料時顯示 ABSTAIN 或「不可計算」，不會推估。</div>';
const STL={TRIGGERED:'已觸發',NEAR:'接近',WATCH:'觀察',INVALIDATED:'已失效',ABSTAIN:'資料不足',EXPIRED:'已過期',OK:'完整',DRY_RUN:'Dry Run（未送出）',SENT:'已送出',FAILED:'失敗',MERGED:'已合併'};
const st=s=>chip(STL[s]||s,s);

async function get(path){
  const ctl=new AbortController(),t=setTimeout(()=>ctl.abort(),15000);
  try{const r=await fetch(base()+'/api/v2/'+path,{cache:'no-store',signal:ctl.signal});
    const txt=await r.text();let j=null;try{j=JSON.parse(txt)}catch(e){}
    if(!j)throw new Error('後端回應不是 JSON（HTTP '+r.status+'）');return {status:r.status,body:j}}
  finally{clearTimeout(t)}
}
function table(cols,rows,cls){
  if(!rows.length)return '<div class="v2-info">沒有資料。</div>';
  return '<div class="tablewrap"><table class="v2-t"><thead><tr>'+cols.map(c=>'<th>'+esc(c[0])+'</th>').join('')+'</tr></thead><tbody>'+
    rows.map((r,i)=>'<tr'+(cls?' class="'+cls+'" data-i="'+i+'"':'')+'>'+cols.map(c=>'<td>'+c[1](r)+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>';
}
function kv(o){return '<div class="v2-kv">'+o.map(x=>'<div>'+esc(x[0])+'<b>'+esc(x[1])+'</b></div>').join('')+'</div>'}
function condSummary(cs){
  if(!cs||!cs.length)return '<span class="muted">—</span>';
  const f=cs.filter(c=>c.status==='fail'),n=cs.filter(c=>c.status==='na'),p=cs.filter(c=>c.status==='pass');
  return chip('通過 '+p.length,'ok')+(f.length?chip('未過 '+f.length,'bad'):'')+(n.length?chip('不可計算 '+n.length,'ABSTAIN'):'')+
    (f.length||n.length?'<div class="muted" style="font-size:11px">'+f.map(c=>'✗ '+esc(c.label)+(c.value!=null?'（'+esc(nf(c.value))+'／'+esc(c.threshold)+'）':'')).concat(n.map(c=>'? '+esc(c.label)+(c.note?'：'+esc(c.note):''))).join('<br>')+'</div>':'');
}
const plan=p=>p?('進場 '+nf(p.entry)+'｜停損 '+nf(p.stop)+'｜目標 '+nf(p.target)+'｜風報比 '+nf(p.rr)):'—';
const mtab=m=>!m||!m.trades?'<div class="muted">沒有交易，不產生績效數字</div>':kv([['交易數',m.trades+(m.sampleOk?'':'（樣本不足）')],['勝率',nf(m.winRatePct,1)+'%'],['平均報酬',nf(m.avgRetPct,2)+'%'],
  ['平均獲利',m.avgWinPct==null?'—':nf(m.avgWinPct,2)+'%'],['平均虧損',m.avgLossPct==null?'—':nf(m.avgLossPct,2)+'%'],['Profit Factor',m.profitFactor==null?'—':nf(m.profitFactor,2)],
  ['Sharpe',m.sharpe==null?'—':nf(m.sharpe,2)],['最大回撤',m.maxDrawdownPct==null?'—':nf(m.maxDrawdownPct,2)+'%'],['年化報酬',m.annualizedPct==null?'—':nf(m.annualizedPct,2)+'%'],['淨損益',nf(m.netPnl,0)]]);

const R={
 v2radar:{path:()=>'radar?min='+encodeURIComponent($('v2radarMin').value||0),render:d=>{
   $('v2radarState').textContent=d.rows.length+' 檔';
   return '<div class="v2-info">'+esc(d.scope)+'。分數由 V2 初始權重計算（技術 30／籌碼 20／基本面 20／量價 30，風險扣分最多 30）；涵蓋率不足者標示資料不足，不補中性分。</div>'+
   table([['代號',r=>'<b>'+esc(r.id)+'</b>'],['資料日',r=>esc(r.asOf)],['狀態',r=>st(r.status)],['總分',r=>r.total==null?'—':nf(r.total,1)],['涵蓋率',r=>r.coverage==null?'—':Math.round(r.coverage*100)+'%'],
    ['風險扣分',r=>r.deduction==null?'—':nf(r.deduction,1)],['策略（日線）',r=>Object.keys(r.strategies||{}).sort().map(k=>chip(k+' '+(STL[r.strategies[k]]||r.strategies[k]),r.strategies[k])).join('')||'—'],
    ['說明',r=>esc(r.reason||'')]],d.rows)}},
 v2picks:{path:()=>'picks',render:d=>{
   if(d.empty)return '<div class="v2-info">'+esc(d.message)+'</div>';
   $('v2picksState').textContent=d.date;
   const card=r=>'<div class="v2-card"><div class="id">'+esc(r.id)+'</div><div class="s">分數 '+(r.total==null?'—':nf(r.total,1))+'｜涵蓋率 '+(r.coverage==null?'—':Math.round(r.coverage*100)+'%')+'｜資料日 '+esc(r.asOf||'—')+'</div></div>';
   return '<div class="subhead">主攻</div><div class="v2-cards">'+(d.attack.map(card).join('')||'<div class="v2-info">沒有符合者（不湊數）</div>')+'</div>'+
     '<div class="subhead">備選</div><div class="v2-cards">'+(d.backup.map(card).join('')||'<div class="v2-info">沒有符合者（不湊數）</div>')+'</div><div class="v2-info">'+esc(d.note)+'</div>'}},
 v2monitor:{path:()=>'monitor',extra:async()=>{const r=await get('status');return r.body.data},render:(d,s)=>{
   $('v2monitorState').textContent=d.date;
   const top=s&&s.initialized?kv([['交易日曆',s.calendar],['盤中階段',s.phase],['Telegram',s.telegram==='live'?'實際發送':'Dry Run'],['下單','永遠停用'],['今日開放計畫',(s.risk.openPlans||[]).length+' / '+s.riskParams.max_open_plans],
     ['今日停損（估算）',s.risk.stops+' 次，約 '+nf(s.risk.plannedLossPct)+'%']]):'';
   return top+'<div class="subhead">策略狀態</div>'+table([['代號',r=>'<b>'+esc(r.stock_id)+'</b>'],['策略',r=>esc(r.strategy_id)],['狀態',r=>st(r.state)],['條件',r=>condSummary(r.conditions)],['計畫',r=>esc(plan(r.plan))],['更新',r=>esc(r.updated_at||'')]],d.states)+
     '<div class="subhead">今日事件</div>'+table([['代號',r=>esc(r.stock_id)],['策略',r=>esc(r.strategy_id)],['類型',r=>esc(r.event_type==='trigger'?'觸發':r.event_type==='invalidated'?'停損失效':r.event_type)],['時間',r=>esc(r.triggered_at)],['價',r=>nf(r.price)],['停損／目標／風報比',r=>nf(r.stop)+' / '+nf(r.target)+' / '+nf(r.rr)]],d.events)+
     '<div class="subhead">最新快照</div>'+table([['代號',r=>esc(r.stock_id)],['時間',r=>esc(r.ts)],['價',r=>nf(r.price)],['累計量（張）',r=>nf(r.cum_volume_lots,0)]],d.snapshots)+'<div class="v2-info">'+esc(d.note)+'</div>'}},
 v2bt:{path:()=>'backtests',render:(d,_,el)=>{
   if(d.error)return '<div class="v2-err">'+esc(d.error)+'</div>';
   $('v2btState').textContent=d.runs.length+' 次回測';
   window.__v2runs=d.runs;
   return '<div class="v2-info">'+esc(d.note)+'。只回測日 K 可重現的規則；盤中規則未回測；成本與滑價為 V2 初始值；樣本不足會標示。點一列看明細。</div>'+
   table([['#',r=>r.runId],['策略',r=>esc(r.strategies)],['期間',r=>esc(r.from+' ～ '+r.to)],['股票數',r=>r.stocks],['交易數',r=>r.overall?r.overall.trades:0],['勝率',r=>r.overall&&r.overall.winRatePct!=null?nf(r.overall.winRatePct,1)+'%':'—'],
    ['Profit Factor',r=>r.overall&&r.overall.profitFactor!=null?nf(r.overall.profitFactor,2):'—'],['最大回撤',r=>r.overall&&r.overall.maxDrawdownPct!=null?nf(r.overall.maxDrawdownPct,2)+'%':'—'],['參數',r=>esc(r.paramsHash)]],d.runs,'click')+'<div id="v2btDetail"></div>'},
   after:()=>{document.querySelectorAll('#v2btBody tr.click').forEach(tr=>tr.onclick=async()=>{
     const run=window.__v2runs[+tr.dataset.i],box=$('v2btDetail');box.innerHTML='載入中…';
     try{const r=await get('backtests?run='+run.runId);const x=r.body.data.run;if(!x){box.innerHTML='<div class="v2-err">找不到明細</div>';return}
       const grp=(o)=>Object.keys(o||{}).map(k=>'<tr><td>'+esc(k)+'</td><td>'+(o[k].trades||0)+'</td><td>'+(o[k].winRatePct==null?'—':nf(o[k].winRatePct,1)+'%')+'</td><td>'+(o[k].avgRetPct==null?'—':nf(o[k].avgRetPct,2)+'%')+'</td><td>'+(o[k].profitFactor==null?'—':nf(o[k].profitFactor,2))+'</td></tr>').join('');
       const gt=(t,o)=>'<div class="subhead">'+t+'</div><div class="tablewrap"><table class="v2-t"><thead><tr><th></th><th>交易</th><th>勝率</th><th>平均報酬</th><th>PF</th></tr></thead><tbody>'+(grp(o)||'<tr><td colspan="5">無</td></tr>')+'</tbody></table></div>';
       box.innerHTML='<div class="subhead">整體（#'+run.runId+'）</div>'+mtab(x.overall)+'<div class="subhead">樣本內（'+esc(x.period.from)+' ～ '+esc(x.period.split)+'）</div>'+mtab(x.inSample)+'<div class="subhead">樣本外（'+esc(x.period.split)+' ～ '+esc(x.period.to)+'）</div>'+mtab(x.outOfSample)+
         gt('分年',x.byYear)+gt('分趨勢（進場當時）',x.byRegime)+gt('分策略',x.byStrategy)+
         '<div class="subhead">假設與限制</div><div class="v2-info">'+(x.warnings||[]).map(esc).join('<br>')+'</div>'+
         '<div class="subhead">交易明細</div>'+table([['代號',r=>esc(r.stock_id)],['進場',r=>esc(r.entry_d)],['出場',r=>esc(r.exit_d)],['進價',r=>nf(r.entry)],['出價',r=>nf(r.exit)],['淨報酬',r=>nf(r.net_ret_pct,2)+'%'],['趨勢',r=>esc(r.regime)]],x.trades||[])+
         '<div class="muted" style="font-size:11px">資料雜湊 '+esc(x.dataHash)+'｜參數雜湊 '+esc(x.paramsHash)+'｜嘗試次數 '+esc(x.trials)+'</div>'
     }catch(e){box.innerHTML='<div class="v2-err">'+esc(e.message)+'</div>'}})}},
 v2notify:{path:()=>'notifications',render:d=>{
   $('v2notifyState').textContent=d.mode==='live'?'實際發送中':'Dry Run';
   return '<div class="v2-info">'+esc(d.note)+'。要實際發送，需在後端設定環境變數 TELEGRAM_MODE=live、TELEGRAM_BOT_TOKEN、TELEGRAM_CHAT_ID（網頁不處理任何金鑰）。</div>'+
   table([['事件',r=>r.event_id],['日期',r=>esc(r.d||'')],['代號',r=>esc(r.stock_id||'')],['策略',r=>esc(r.strategy_id||'')],['類型',r=>esc(r.event_type||'')],['狀態',r=>st(r.state)],['嘗試',r=>r.attempts],['送出時間',r=>esc(r.sent_at||'—')],
    ['錯誤',r=>esc(r.last_error||'')],['訊息',r=>'<details><summary>展開</summary><pre style="white-space:pre-wrap;margin:6px 0 0;font-size:12px">'+esc(r.message||'')+'</pre></details>']],d.rows)}},
 v2health:{path:()=>'health',render:d=>{
   $('v2healthState').textContent=d.jobs.some(j=>!j.ok)?'有失敗工作':'正常';
   return '<div class="subhead">排程工作最近一次</div>'+table([['工作',r=>esc(r.job)],['時間',r=>esc(r.ts)],['結果',r=>r.ok?chip('成功','ok'):chip('失敗','bad')],['耗時 ms',r=>nf(r.duration_ms,0)],['錯誤',r=>esc(r.error||'')]],d.jobs)+
     '<div class="subhead">資料新鮮度</div>'+table([['代號',r=>esc(r.id)],['日 K 最新',r=>esc(r.barsLatest||'—')],['日 K 根數',r=>r.barsCount],['法人最新',r=>esc(r.chipsLatest||'—')],
       ['快照累積日數',r=>r.snapshotDays+(r.snapshotDays<d.minSnapshotDays?' '+chip('量比不可計算','warn'):'')]],d.freshness)+
     '<div class="subhead">近期失敗</div>'+table([['工作',r=>esc(r.job)],['時間',r=>esc(r.ts)],['錯誤',r=>esc(r.error||'')]],d.recentFailures)+'<div class="v2-info">'+esc(d.note)+'</div>'}}
};
let timer=null;
async function load(name){
  const t=R[name],box=$(name+'Body');if(!t||!box)return;
  box.innerHTML='<div class="v2-info">載入中…</div>';
  try{const r=await get(t.path());
    if(!r.body.ok){const e=r.body.error||{};box.innerHTML='<div class="v2-err"><b>無法取得資料（'+esc(e.code||r.status)+'）：</b>'+esc(e.message||'未知錯誤')+'</div>'+DISC;return}
    const d=r.body.data;
    if(!d.initialized){box.innerHTML='<div class="v2-info">'+esc(d.message||'V2 資料庫尚未建立')+'</div>'+DISC;return}
    const extra=t.extra?await t.extra().catch(()=>null):null;
    box.innerHTML=t.render(d,extra)+DISC;if(t.after)t.after();
  }catch(e){box.innerHTML='<div class="v2-err"><b>無法連到後端：</b>'+esc(e.name==='AbortError'?'等待逾時':e.message)+'<br>這些分頁需要本機（或你自己部署）的 Python 後端與 V2 資料庫，不會用假資料代替。請先執行 <code>run_api.bat</code>，並在後端資料夾執行 <code>python -m stockcore.v2.cli migrate</code>。</div>'+DISC}
}
const MAP={v2radar:'v2radarGo',v2picks:'v2picksGo',v2monitor:'v2monitorGo',v2bt:'v2btGo',v2notify:'v2notifyGo',v2health:'v2healthGo'};
Object.keys(MAP).forEach(n=>{
  const tb=document.querySelector('.tab[data-tab="'+n+'"]');if(tb)tb.addEventListener('click',()=>load(n));
  const b=$(MAP[n]);if(b)b.onclick=()=>load(n);
});
const au=$('v2monitorAuto');if(au)au.onchange=()=>{clearInterval(timer);if(au.checked)timer=setInterval(()=>{if($('view-v2monitor').classList.contains('active'))load('v2monitor')},60000)};
window.v2Load=load;
})();
