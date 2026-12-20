/* 一鍵分析儀表板：資料全部來自 Python 後端 /api/v1/analysis（含指標序列），前端只負責顯示與互動。
   後端沒開時顯示明確說明，不補假資料。 */
(function(){
'use strict';
const $=id=>document.getElementById(id);
const esc=s=>String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const DEF='http://127.0.0.1:8765';
const base=()=>{if(window.__rtOverride)return String(window.__rtOverride).replace(/\/+$/,'');try{return(localStorage.getItem('rt_base')||DEF).replace(/\/+$/,'')}catch(e){return DEF}};
const nf=(v,d=2)=>v==null||!isFinite(v)?'—':Number(v).toLocaleString('zh-TW',{minimumFractionDigits:d,maximumFractionDigits:d});
const pct=(v,d=1)=>v==null||!isFinite(v)?'—':(v>0?'+':'')+nf(v,d)+'%';
const UP='#38cda5',DN='#f47b80',TXT='#8fa6b7',GRID='#223a4c',GOLD='#f5cb84',BLUE='#72aaf2',PURP='#b7a1fb',ORG='#ff9d5c';
const KL={neckline:'頸線',top:'頭部',bottom:'底部',measuredTarget:'量度目標',upperBoundary:'上緣',lowerBoundary:'下緣',prior20High:'前 20 日高',prior20Low:'前 20 日低',volumeRatio:'量比',sma20:'SMA20',sma60:'SMA60'},ST={confirmed:'已確認',forming:'形成中',weak_volume:'量能不足'};
const S={D:null,id:null,busy:false,n:120,end:null,hover:null,
  tog:{sma5:false,sma20:true,sma60:true,sma120:false,bb:false,vwap20:false,levels:true,fib:false,vol:true,rsi:true,macd:true,kd:false,adx:false}};

async function api(path,opt){
  const ctl=new AbortController(),t=setTimeout(()=>ctl.abort(),(opt&&opt.timeout)||90000);
  try{const r=await fetch(base()+path,Object.assign({cache:'no-store',signal:ctl.signal},opt||{}));
    const txt=await r.text();let j=null;try{j=JSON.parse(txt)}catch(e){}
    if(!j)throw new Error('後端回應不是 JSON（HTTP '+r.status+'）');
    return {status:r.status,body:j}}
  finally{clearTimeout(t)}
}

/* ---------- 後端狀態 ---------- */
async function health(){
  const el=$('azBackend');
  try{const r=await api('/api/v1/health',{timeout:4000});
    if(r.body&&r.body.ok!==false){el.className='az-chip ok';el.textContent='後端：已連線 '+base().replace(/^https?:\/\//,'');return true}
    el.className='az-chip bad';el.textContent='後端：回應異常';return false}
  catch(e){el.className='az-chip bad';el.textContent='後端：未連線';return false}
}
function offline(msg){
  $('azMsg').innerHTML='<div class="az-err"><b>無法取得分析資料：</b>'+esc(msg)+'<br>這個分頁需要本機（或你自己部署）的 Python 後端，不會用假資料代替。<br>① 在 <code>D:\\抓資料程式</code> 執行 <code>run_api.bat</code>（預設 <code>http://127.0.0.1:8765</code>）；② 若從 https 網頁連本機，Chrome 會詢問「本機網路存取」，請按允許；③ 後端在雲端時，在網址後面加 <code>?rt=https://你的網域</code> 一次即可記住（或用主頁「即時報價」方塊的網址欄）。<div class="actions" style="margin-top:10px"><button class="btn" id="azLegacy" type="button">改用內建舊版分析（瀏覽器直連資料源）</button></div></div>';
  const b=$('azLegacy');if(b)b.onclick=()=>{try{const t=$('ticker'),q=$('azQ').value.trim();if(t&&q)t.value=q}catch(e){}if(window.tab)window.tab('analysis');const f=$('fetchBtn')||document.querySelector('[data-act="fetch"]');if(f)f.click()};
}

/* ---------- 主流程 ---------- */
async function run(q){
  q=(q||$('azQ').value).trim();if(!q||S.busy)return;
  S.busy=true;$('azGo').disabled=true;$('azMsg').innerHTML='<div class="progress">分析中：取得日 K、籌碼、財報並計算指標（首次約 10–30 秒，之後走快取）…</div>';
  try{
    const r=await api('/api/v1/analysis?series=1&q='+encodeURIComponent(q));
    if(!r.body.ok){const e=r.body.error||{};$('azOut').style.display='none';
      $('azMsg').innerHTML='<div class="az-err"><b>無法產生報告（'+esc(e.code||r.status)+'）：</b>'+esc(e.message||'未知錯誤')+'<br>系統不會用假資料補位。請確認代碼，或稍後再試。</div>';return}
    S.D=r.body.data;S.id=S.D.symbol.id;S.n=Math.min(120,S.D.chart.n);S.end=S.D.chart.n;$('azMsg').innerHTML='';
    render();applySync();
  }catch(e){$('azOut').style.display='none';offline(e.name==='AbortError'?'等待逾時':e.message);health()}
  finally{S.busy=false;$('azGo').disabled=false}
}


/* ---------- 同步到左側「01 分析參數」 ---------- */
function setField(id,val,ev){const el=$(id);if(!el)return false;if(el.value===String(val))return false;el.value=val;for(const e of(ev||['input','change']))el.dispatchEvent(new Event(e,{bubbles:true}));return true}
function syncTo01(){
  const D=S.D,sy=D.symbol,done=[],F=D.fundamentals,K=D.keyLevels;
  if(!sy||!sy.id)return[];
  if(setField('ticker',sy.id,['input']))done.push('代碼');else done.push('代碼（相同）');
  if(sy.name&&setField('company',sy.name,['input']))done.push('公司名稱');
  const mk=({twse:'TWSE',tpex:'TPEX'})[sy.market];if(mk&&setField('market',mk,['change']))done.push('市場 '+mk);
  const fib=K.fibonacci;if(fib){const m=fib.direction==='up_leg'?'rise':fib.direction==='down_leg'?'fall':null;if(m&&setField('fibmode',m,['change']))done.push('Fibonacci '+(m==='rise'?'低→高':'高→低'))}
  if(F&&F.annual&&F.annual.length){
    const fin={symbol:sy.id,industry:sy.industry||'',unit:'億元',years:F.annual,pe:F.valuation.per>0?F.valuation.per:null,peerPE:null,
      source:'StockCore Python 後端（FinMind 綜合損益表／資產負債表／本益比）。年度由四季合計；ROE＝歸屬母公司淨利÷期初期末平均母公司權益；營收單位億元；同業本益比未提供（不推定）',asof:K.asOf};
    const old=($('fin')&&$('fin').value)||'';let keep={};try{if(old.trim())keep=JSON.parse(old)}catch(e){}
    if(keep.symbol===sy.id)for(const k of['products','moat','risks'])if(keep[k])fin[k]=keep[k]; // 同一檔才保留你自己寫的產品／護城河／風險文字，換股就不沿用
    if(setField('fin',JSON.stringify(fin,null,1),['input']))done.push('財報 JSON（'+F.annual.length+' 年）')}
  const pv=(D.structure&&D.structure.pivots||[]).slice(-8).map(p=>+Number(p.price).toFixed(2));
  if(pv.length>=3&&setField('wave',pv.join(','),['input']))done.push('波浪轉折點（'+pv.length+' 點）');
  return done}
function applySync(){
  const n=$('azSyncNote');if(!$('azSync').checked||!S.D){n.style.display='none';return}
  try{const d=syncTo01();n.className='az-chip ok';n.textContent='已同步到 01：'+(d.join('、')||'無變動');n.style.display=''}
  catch(e){n.className='az-chip bad';n.textContent='同步失敗：'+e.message;n.style.display=''}
}

/* ---------- 版面 ---------- */
function render(){
  const D=S.D,L=D.indicators.latest,F=D.fundamentals,K=D.keyLevels,sy=D.symbol;
  $('azOut').style.display='';
  $('azTitle').textContent=sy.id+' '+(sy.name||'')+'｜一鍵分析';
  const dq=D.dataQuality,srcOk=D.sources.filter(s=>s.ok).length;
  $('azMeta').innerHTML=[
    '<span class="az-chip">'+esc(({twse:'上市',tpex:'上櫃'})[sy.market]||sy.market||'市場未知')+'・'+esc(({stock:'普通股',etf:'ETF',preferred:'特別股'})[sy.category]||sy.category)+'</span>',
    '<span class="az-chip">資料 '+esc(D.period.start)+' ～ '+esc(D.period.end)+'（'+D.period.bars+' 根）</span>',
    '<span class="az-chip '+(dq.ok?'ok':'warn')+'">資料品質 '+(dq.ok?'通過':'有警示')+'｜來源 '+srcOk+'/'+D.sources.length+'</span>',
    dq.provisionalLastBar?'<span class="az-chip warn">最新一根為未收盤暫時值</span>':''].join('');
  const lean=D.lean;
  const tiles=[
    ['最新收盤',nf(K.close),K.asOf+'（未還原價）'],
    ['條件傾向',lean.label,'多 '+lean.bullConditions+' 項／空 '+lean.bearConditions+' 項成立'],
    ['RSI14',nf(L.rsi14,1),L.rsi14>=70?'過熱區':L.rsi14<=30?'超賣區':'中性區'],
    ['ADX14',nf(L.adx,1),'+DI '+nf(L.plusDI,1)+' / −DI '+nf(L.minusDI,1)],
    ['ATR14',nf(L.atr14),'占股價 '+nf(L.atr14/K.close*100,1)+'%']];
  if(F){const v=F.valuation;tiles.push(['本益比',nf(v.per,1),v.perPercentile!=null?'歷史第 '+nf(v.perPercentile,0)+' 百分位':'歷史不足不計分位'],['ROE（近四季）',F.roe.pct==null?'—':nf(F.roe.pct,1)+'%','近四季 EPS '+nf(F.ttm.eps)])}
  $('azTiles').innerHTML=tiles.map(t=>'<div class="az-tile"><div class="k">'+esc(t[0])+'</div><div class="v">'+esc(t[1])+'</div><div class="s">'+esc(t[2])+'</div></div>').join('');
  tools();draw();
  $('azScen').innerHTML=scen('bull','多方情境',D.bullCase)+scen('bear','空方情境',D.bearCase);
  $('azLevels').innerHTML=levels();$('azStruct').innerHTML=struct();$('azFund').innerHTML=fund();$('azChips').innerHTML=chips();
  $('azRisks').innerHTML=D.risks.map(r=>'<div class="az-risk"><span class="az-sev '+esc(r.severity)+'">'+esc(({high:'高',medium:'中',low:'低',info:'提醒'})[r.severity]||r.severity)+'</span>'+esc(r.text)+'</div>').join('');
  $('azSrc').innerHTML=sources();$('azDisc').textContent=D.disclaimer+'　產出時間 '+D.generatedAt+'。';
}
function scen(cls,title,c){
  const li=a=>a&&a.length?'<ul>'+a.map(x=>'<li>'+esc(x)+'</li>').join('')+'</ul>':'<div class="xnote" style="margin:4px 0">目前沒有成立的條件</div>';
  let h='<div class="az-case '+cls+'"><h4>'+title+'</h4>'+li(c.conditions);
  if(c.trigger)h+='<div class="az-kv"><b>觸發</b>'+nf(c.trigger.price)+'（'+esc(c.trigger.rule)+'）</div>';
  if(c.targets&&c.targets.length)h+='<div class="az-kv"><b>參考目標</b>'+c.targets.map(x=>nf(x)).join('、')+'</div>';
  if(c.invalidation)h+='<div class="az-kv"><b>失效</b>'+nf(c.invalidation.price)+'（'+esc(c.invalidation.rule)+'）</div>';
  if(c.patterns&&c.patterns.length)h+='<div class="az-kv"><b>型態</b>'+c.patterns.map(esc).join('、')+'</div>';
  if(c.elliott&&c.elliott.length)h+='<div class="az-kv"><b>艾略特候選</b>'+c.elliott.map(e=>(e.complete?'完成':'進行中')+'・信心 '+nf(e.confidence,2)+'・失效價 '+nf(e.invalidation)).join('；')+'</div>';
  return h+'</div>';
}
function levels(){
  const K=S.D.keyLevels,row=(a,cls)=>a.map(x=>'<tr><td class="'+cls+'">'+nf(x.price)+'</td><td>'+esc(x.basis)+'</td></tr>').join('')||'<tr><td colspan="2" class="muted">無</td></tr>';
  const ma=Object.entries(K.movingAverages).map(([k,v])=>k.toUpperCase()+' '+nf(v)).join('　');
  return '<div class="xnote" style="margin:0 0 6px">收盤 '+nf(K.close)+'｜'+esc(ma)+'｜布林 '+nf(K.bollinger.lower)+' / '+nf(K.bollinger.mid)+' / '+nf(K.bollinger.upper)+'｜VWAP20 '+nf(K.vwap20)+'</div>'
    +'<div class="tablewrap"><table class="az-t"><thead><tr><th>壓力</th><th>依據</th></tr></thead><tbody>'+row(K.resistance.slice().reverse(),'down')+'</tbody></table></div>'
    +'<div class="tablewrap" style="margin-top:8px"><table class="az-t"><thead><tr><th>支撐</th><th>依據</th></tr></thead><tbody>'+row(K.support,'up')+'</tbody></table></div>'
    +(K.atrStop?'<div class="xnote">波動停損參考：'+nf(K.atrStop.price)+'（'+esc(K.atrStop.basis)+'）</div>':'');
}
function struct(){
  const D=S.D,P=D.structure.patterns,E=D.elliott;
  let h=P.length?P.map(p=>'<div class="az-case '+(p.bias==='bull'?'bull':p.bias==='bear'?'bear':'')+'" style="margin-bottom:8px"><b>'+esc(p.name)+'</b> <span class="az-chip">'+esc(ST[p.status]||p.status)+'</span><div class="az-kv" style="margin-top:4px">'+Object.entries(p.keyLevels||{}).map(([k,v])=>'<b>'+esc(KL[k]||k)+'</b>'+nf(v)).join('　')+'</div><div class="xnote" style="margin:3px 0 0">'+esc(p.rule)+'</div></div>').join(''):'<div class="xnote">目前沒有符合規則的型態</div>';
  h+='<div class="xnote">'+esc(E.disclaimer)+'</div>';
  h+=E.candidates.length?E.candidates.map(e=>'<div class="az-case '+(e.direction==='bull'?'bull':'bear')+'" style="margin-bottom:8px"><b>'+(e.direction==='bull'?'上升':'下降')+'推動浪候選</b> <span class="az-chip">'+(e.complete?'五浪完成':'浪 5 進行中')+'</span> <span class="az-chip">信心 '+nf(e.confidence,2)+'</span><div class="az-kv" style="margin-top:4px">'+e.points.map(p=>'<b>浪'+esc(p.wave)+'</b>'+nf(p.price)).join('　')+'</div><div class="az-kv"><b>失效價</b>'+nf(e.invalidation.price)+'</div></div>').join(''):'<div class="xnote">近期轉折點沒有通過規則檢查的推動浪候選</div>';
  return h;
}
function fund(){
  const F=S.D.fundamentals;if(!F)return '<div class="xnote">'+(S.D.symbol.category==='etf'?'ETF 不適用財報分析。':'基本面資料取得不完整，未列示。')+'</div>';
  const q=F.quarters[F.quarters.length-1],v=F.valuation,m=F.monthlyRevenue,c=F.cashflow;
  const rows=[['最新季 '+q.date,'EPS '+nf(q.eps)+'（年增 '+pct(q.epsYoyPct)+'）'],['近四季 EPS',nf(F.ttm.eps)+'（'+F.ttm.period[0]+' ～ '+F.ttm.period[1]+'）'],['ROE',F.roe.pct==null?'—':nf(F.roe.pct,2)+'%'],
    ['毛利／營益／淨利率',nf(q.grossMarginPct,1)+'% ／ '+nf(q.operatingMarginPct,1)+'% ／ '+nf(q.netMarginPct,1)+'%'],['營收年增（季）',pct(q.revenueYoyPct)],
    ['月營收 '+(m.latestMonth||'—'),'年增 '+pct(m.yoyPct)+'（近 3 月平均 '+pct(m.yoy3mAvgPct)+'）'],
    ['近四季自由現金流',c.fcfTtm==null?'—（資料不足或不適用）':nf(c.fcfTtm,0)],['營業現金流／淨利',c.cfoToNetIncome==null?'—':nf(c.cfoToNetIncome,2)],
    ['本益比／股價淨值比',nf(v.per,2)+' ／ '+nf(v.pbr,2)],['殖利率',v.dividendYieldPct==null?'—':nf(v.dividendYieldPct,2)+'%'],['負債比',F.balance&&F.balance.debtRatioPct!=null?nf(F.balance.debtRatioPct,1)+'%':'—']];
  let h='<div class="tablewrap"><table class="az-t"><tbody>'+rows.map(r=>'<tr><td class="muted">'+esc(r[0])+'</td><td>'+esc(r[1])+'</td></tr>').join('')+'</tbody></table></div>';
  if(F.signals&&F.signals.length)h+='<div style="margin-top:8px">'+F.signals.map(s=>'<div class="az-risk"><span class="az-sev '+(s.tag==='bull'?'low':'medium')+'" style="'+(s.tag==='bull'?'color:var(--aqua);border-color:#2c7f6c':'')+'">'+(s.tag==='bull'?'正面':'留意')+'</span>'+esc(s.text)+'</div>').join('')+'</div>';
  if(F.quality&&F.quality.missing&&F.quality.missing.length)h+='<div class="xnote">缺少資料：'+F.quality.missing.map(esc).join('、')+'</div>';
  return h;
}
function chips(){
  const c=S.D.chips;if(!c)return '<div class="xnote">三大法人資料未取得。</div>';
  const z=v=>nf(v/1000,0),cl=v=>v>0?'up':v<0?'down':'';
  const r=(k,l)=>'<tr><td>'+l+'</td><td class="num '+cl(c.sum5[k])+'">'+z(c.sum5[k])+'</td><td class="num '+cl(c.sum20[k])+'">'+z(c.sum20[k])+'</td></tr>';
  return '<div class="tablewrap"><table class="az-t"><thead><tr><th>單位：張</th><th class="num">近 5 日</th><th class="num">近 20 日</th></tr></thead><tbody>'+r('foreign','外資')+r('trust','投信')+r('dealer','自營商')+r('total','合計')+'</tbody></table></div><div class="xnote">截至 '+esc(c.asOf)+'；外資'+(c.foreignStreakDays>0?'連續買超 '+c.foreignStreakDays+' 日':c.foreignStreakDays<0?'連續賣超 '+(-c.foreignStreakDays)+' 日':'當日持平')+'</div>';
}
function sources(){
  const D=S.D;
  let h='<div class="tablewrap"><table class="az-t"><thead><tr><th>資料集</th><th>來源</th><th>資料期間</th><th>取得時間</th><th>狀態</th></tr></thead><tbody>'+D.sources.map(s=>{
    const per=s.period?(s.period.start||'')+' ～ '+(s.period.end||''):'—';
    const st=!s.ok?'<span class="az-chip bad">失敗：'+esc((s.error||{}).message||'')+'</span>':s.stale?'<span class="az-chip warn">過期快取</span>':'<span class="az-chip ok">'+(s.cached?'快取':'即時取得')+'</span>';
    return '<tr><td>'+esc(s.dataset)+'</td><td>'+esc(s.source||'—')+'</td><td>'+esc(per)+'</td><td>'+esc(s.fetchedAt||'—')+'</td><td>'+st+'</td></tr>'}).join('')+'</tbody></table></div>';
  const w=D.dataQuality.priceWarnings;if(w.length)h+='<div class="xnote">日 K 警示：'+w.map(x=>esc(x.message||x.code)).join('；')+'</div>';
  h+='<div class="xnote">指標說明：'+D.indicators.notes.map(esc).join('；')+'</div>';
  return h;
}

/* ---------- 圖表工具列 ---------- */
function tools(){
  const T=S.tog,cb=(k,l)=>'<label><input type="checkbox" data-t="'+k+'"'+(T[k]?' checked':'')+'>'+l+'</label>';
  $('azTools').innerHTML='<div class="grp az-rng">'+[[60,'60 日'],[120,'120 日'],[250,'250 日'],[0,'全部']].map(r=>'<button type="button" data-r="'+r[0]+'">'+r[1]+'</button>').join('')+'</div>'
   +'<div class="grp">'+cb('sma5','SMA5')+cb('sma20','SMA20')+cb('sma60','SMA60')+cb('sma120','SMA120')+cb('bb','布林')+cb('vwap20','VWAP20')+'</div>'
   +'<div class="grp">'+cb('levels','支撐壓力')+cb('fib','費波那契')+'</div>'
   +'<div class="grp">'+cb('vol','成交量')+cb('rsi','RSI')+cb('macd','MACD')+cb('kd','KD')+cb('adx','ADX')+'</div>';
  $('azTools').querySelectorAll('input[data-t]').forEach(i=>i.onchange=()=>{T[i.dataset.t]=i.checked;draw()});
  $('azTools').querySelectorAll('button[data-r]').forEach(b=>b.onclick=()=>{const n=+b.dataset.r,N=S.D.chart.n;S.n=n?Math.min(n,N):N;S.end=N;draw()});
}

/* ---------- K 線（canvas） ---------- */
function layout(H,subs){const gap=8,top=8,sub=84,bottom=22;const mainH=Math.max(180,H-top-bottom-subs.length*(sub+gap));const P=[{k:'main',y:top,h:mainH}];let y=top+mainH+gap;for(const k of subs){P.push({k,y,h:sub});y+=sub+gap}return P}
function draw(){
  const cv=$('azCv'),D=S.D;if(!cv||!D)return;const C=D.chart,T=S.tog,W=cv.parentElement.clientWidth-20;if(W<80)return;
  const subs=['vol','rsi','macd','kd','adx'].filter(k=>T[k]);const H=360+subs.length*92;
  const dpr=window.devicePixelRatio||1;cv.width=Math.round(W*dpr);cv.height=Math.round(H*dpr);cv.style.width=W+'px';cv.style.height=H+'px';
  const g=cv.getContext('2d');g.setTransform(dpr,0,0,dpr,0,0);g.clearRect(0,0,W,H);g.font='11px system-ui,sans-serif';g.textBaseline='middle';
  const N=C.n;S.n=Math.max(20,Math.min(S.n,N));S.end=Math.max(S.n,Math.min(S.end==null?N:S.end,N));
  const a=S.end-S.n,b=S.end,padL=6,padR=58,cw=(W-padL-padR)/S.n,X=i=>padL+(i-a+.5)*cw;
  const P=layout(H,subs);S._geom={a,b,cw,padL,padR,W,H,P};
  const sx=C.series;
  // 主圖
  const m=P[0];let lo=1e18,hi=-1e18;const ov=[];
  const add=(arr,col,w)=>{ov.push([arr,col,w||1.3]);for(let i=a;i<b;i++){const v=arr[i];if(v!=null){if(v<lo)lo=v;if(v>hi)hi=v}}};
  for(let i=a;i<b;i++){if(C.low[i]<lo)lo=C.low[i];if(C.high[i]>hi)hi=C.high[i]}
  if(T.sma5)add(sx.sma5,GOLD);if(T.sma20)add(sx.sma20,BLUE);if(T.sma60)add(sx.sma60,PURP);if(T.sma120)add(sx.sma120,ORG);if(T.vwap20)add(sx.vwap20,'#e5e5e5',1.1);
  if(T.bb){add(sx.bb.upper,'#6f8fa8',1);add(sx.bb.lower,'#6f8fa8',1)}
  const padp=(hi-lo)*.06||1;lo-=padp;hi+=padp;const Y=v=>m.y+(hi-v)/(hi-lo)*m.h;
  grid(g,m,lo,hi,W,padL,padR,v=>nf(v,v>=100?1:2));
  if(T.bb){g.beginPath();let st=false;for(let i=a;i<b;i++){const v=sx.bb.upper[i];if(v==null)continue;const x=X(i);st?g.lineTo(x,Y(v)):(g.moveTo(x,Y(v)),st=true)}for(let i=b-1;i>=a;i--){const v=sx.bb.lower[i];if(v==null)continue;g.lineTo(X(i),Y(v))}g.closePath();g.fillStyle='rgba(111,143,168,.10)';g.fill()}
  if(T.levels||T.fib){const K=D.keyLevels;const lines=[];
    if(T.levels){K.support.slice(0,3).forEach(x=>lines.push([x.price,UP,'支撐 '+x.basis]));K.resistance.slice(0,3).forEach(x=>lines.push([x.price,DN,'壓力 '+x.basis]))}
    if(T.fib&&K.fibonacci)K.fibonacci.retracement.forEach(x=>lines.push([x.price,PURP,'Fib '+(x.ratio*100).toFixed(1)+'%']));
    g.save();g.setLineDash([5,4]);g.lineWidth=1;for(const[p,c,l]of lines){if(p<lo||p>hi)continue;g.strokeStyle=c;g.globalAlpha=.65;g.beginPath();g.moveTo(padL,Y(p));g.lineTo(W-padR,Y(p));g.stroke()}g.restore();
    g.font='10px system-ui,sans-serif';g.textAlign='left';let lastY=-99;for(const[p,c,l]of lines.filter(z=>z[0]>=lo&&z[0]<=hi).sort((u,v)=>Y(u[0])-Y(v[0]))){const yy=Y(p);if(yy-lastY<12)continue;lastY=yy;g.fillStyle=c;g.globalAlpha=.9;g.fillText(l,padL+4,yy-6)}g.globalAlpha=1;g.font='11px system-ui,sans-serif'}
  for(const[arr,col,w]of ov){g.strokeStyle=col;g.lineWidth=w;g.beginPath();let st=false;for(let i=a;i<b;i++){const v=arr[i];if(v==null){st=false;continue}st?g.lineTo(X(i),Y(v)):(g.moveTo(X(i),Y(v)),st=true)}g.stroke()}
  const bw=Math.max(1,cw*.62);
  for(let i=a;i<b;i++){const up=C.close[i]>=C.open[i],col=up?UP:DN,x=X(i);g.strokeStyle=col;g.fillStyle=col;g.lineWidth=1;g.beginPath();g.moveTo(x,Y(C.high[i]));g.lineTo(x,Y(C.low[i]));g.stroke();
    const y1=Y(C.open[i]),y2=Y(C.close[i]);g.fillRect(x-bw/2,Math.min(y1,y2),bw,Math.max(1,Math.abs(y2-y1)))}
  // 副圖
  for(const p of P.slice(1)){
    if(p.k==='vol'){let mx=0;for(let i=a;i<b;i++)mx=Math.max(mx,C.volume[i]);grid(g,p,0,mx/1000,W,padL,padR,v=>nf(v,0),2);const Yv=v=>p.y+p.h-v/mx*p.h;
      for(let i=a;i<b;i++){g.fillStyle=C.close[i]>=C.open[i]?UP:DN;g.globalAlpha=.75;g.fillRect(X(i)-bw/2,Yv(C.volume[i]),bw,p.y+p.h-Yv(C.volume[i]))}g.globalAlpha=1;
      const vs=sx.volSma20;sub(g,vs,a,b,X,v=>Yv(v),GOLD);label(g,p,'成交量（張）＋20 日均量')}
    else if(p.k==='rsi'){const Yr=v=>p.y+(100-v)/100*p.h;grid(g,p,0,100,W,padL,padR,v=>nf(v,0),2,[30,70]);sub(g,sx.rsi14,a,b,X,Yr,BLUE);label(g,p,'RSI14')}
    else if(p.k==='macd'){const M=sx.macd;let mx=0;for(let i=a;i<b;i++)for(const k of['dif','signal','hist']){const v=M[k][i];if(v!=null)mx=Math.max(mx,Math.abs(v))}mx=mx||1;const Ym=v=>p.y+p.h/2-v/mx*p.h/2*.92;
      grid(g,p,-mx,mx,W,padL,padR,v=>nf(v,2),2,[0]);for(let i=a;i<b;i++){const v=M.hist[i];if(v==null)continue;g.fillStyle=v>=0?UP:DN;g.globalAlpha=.7;const y0=Ym(0),y1=Ym(v);g.fillRect(X(i)-bw/2,Math.min(y0,y1),bw,Math.max(1,Math.abs(y1-y0)))}g.globalAlpha=1;
      sub(g,M.dif,a,b,X,Ym,GOLD);sub(g,M.signal,a,b,X,Ym,BLUE);label(g,p,'MACD（DIF 黃／訊號 藍／柱）')}
    else if(p.k==='kd'){const Yk=v=>p.y+(100-v)/100*p.h;grid(g,p,0,100,W,padL,padR,v=>nf(v,0),2,[20,80]);sub(g,sx.kd.k,a,b,X,Yk,GOLD);sub(g,sx.kd.d,a,b,X,Yk,BLUE);label(g,p,'KD（K 黃／D 藍）')}
    else if(p.k==='adx'){let mx=40;for(let i=a;i<b;i++)for(const k of[sx.adx,sx.plusDI,sx.minusDI]){const v=k[i];if(v!=null)mx=Math.max(mx,v)}const Ya=v=>p.y+(mx-v)/mx*p.h;grid(g,p,0,mx,W,padL,padR,v=>nf(v,0),2,[25]);sub(g,sx.adx,a,b,X,Ya,'#e5e5e5');sub(g,sx.plusDI,a,b,X,Ya,UP);sub(g,sx.minusDI,a,b,X,Ya,DN);label(g,p,'ADX（白）＋DI（綠／紅）')}
  }
  // x 軸日期
  g.fillStyle=TXT;g.textAlign='center';const last=P[P.length-1],yb=last.y+last.h+13;const step=Math.max(1,Math.round(S.n/6));for(let i=a;i<b;i+=step)g.fillText(C.dates[i].slice(2),Math.max(padL+26,Math.min(W-padR-26,X(i))),yb);
  // 十字線
  const h=S.hover;if(h&&h.i>=a&&h.i<b){const x=X(h.i);g.strokeStyle='rgba(200,220,235,.45)';g.lineWidth=1;g.setLineDash([3,3]);g.beginPath();g.moveTo(x,P[0].y);g.lineTo(x,last.y+last.h);g.stroke();
    const pp=P.find(p=>h.y>=p.y&&h.y<=p.y+p.h);if(pp&&pp.k==='main'){g.beginPath();g.moveTo(padL,h.y);g.lineTo(W-padR,h.y);g.stroke();g.setLineDash([]);const pv=hi-(h.y-m.y)/m.h*(hi-lo);g.fillStyle='#1e3448';g.fillRect(W-padR+1,h.y-9,padR-2,18);g.fillStyle='#e8f1f5';g.textAlign='left';g.fillText(nf(pv,pv>=100?1:2),W-padR+4,h.y)}else g.setLineDash([]);
    tip(g,h.i,W,padL)}
  g.textAlign='left';
}
function grid(g,p,lo,hi,W,padL,padR,fmt,nt,marks){g.strokeStyle=GRID;g.lineWidth=1;g.fillStyle=TXT;g.textAlign='left';g.strokeRect(padL+.5,p.y+.5,W-padL-padR,p.h);
  const n=nt||5;for(let k=0;k<=n;k++){const v=lo+(hi-lo)*k/n,y=p.y+p.h-(p.h*k/n);if(k>0&&k<n){g.beginPath();g.moveTo(padL,y);g.lineTo(W-padR,y);g.stroke()}g.fillText(fmt(v),W-padR+4,y)}
  if(marks)for(const mv of marks){const y=p.y+p.h-(mv-lo)/(hi-lo)*p.h;g.save();g.setLineDash([4,3]);g.strokeStyle='#3b5a70';g.beginPath();g.moveTo(padL,y);g.lineTo(W-padR,y);g.stroke();g.restore()}}
function sub(g,arr,a,b,X,Y,col){g.strokeStyle=col;g.lineWidth=1.2;g.beginPath();let st=false;for(let i=a;i<b;i++){const v=arr[i];if(v==null){st=false;continue}st?g.lineTo(X(i),Y(v)):(g.moveTo(X(i),Y(v)),st=true)}g.stroke()}
function label(g,p,t){g.fillStyle='#b5c9d2';g.textAlign='left';g.fillText(t,10,p.y+10)}
function tip(g,i,W,padL){
  const D=S.D,C=D.chart,sx=C.series,T=S.tog;const prev=i>0?C.close[i-1]:null,chg=prev?(C.close[i]/prev-1)*100:null;
  const L=[[C.dates[i],''],['開 '+nf(C.open[i]),'高 '+nf(C.high[i])],['低 '+nf(C.low[i]),'收 '+nf(C.close[i])+(chg!=null?'（'+pct(chg,2)+'）':'')],['量 '+nf(C.volume[i]/1000,0)+' 張','']];
  const v=(k,arr,d)=>{const x=arr[i];if(x!=null)L.push([k+' '+nf(x,d==null?2:d),''])};
  if(T.sma5)v('SMA5',sx.sma5);if(T.sma20)v('SMA20',sx.sma20);if(T.sma60)v('SMA60',sx.sma60);if(T.sma120)v('SMA120',sx.sma120);if(T.vwap20)v('VWAP20',sx.vwap20);
  if(T.bb){v('布林上',sx.bb.upper);v('布林下',sx.bb.lower)}if(T.rsi)v('RSI14',sx.rsi14,1);if(T.macd){v('DIF',sx.macd.dif);v('訊號',sx.macd.signal);v('柱',sx.macd.hist)}if(T.kd){v('K',sx.kd.k,1);v('D',sx.kd.d,1)}if(T.adx){v('ADX',sx.adx,1);v('+DI',sx.plusDI,1);v('−DI',sx.minusDI,1)}
  const bw=170,lh=16,bh=L.length*lh+8,G=S._geom,left=(G.padL+(i-G.a+.5)*G.cw)>W/2;const bx=left?padL+8:W-58-bw-8,by=10;
  g.fillStyle='rgba(12,26,40,.92)';g.strokeStyle='#365066';g.lineWidth=1;g.fillRect(bx,by,bw,bh);g.strokeRect(bx+.5,by+.5,bw,bh);g.fillStyle='#e8f1f5';g.textAlign='left';
  L.forEach((r,k)=>{g.fillText(r[0],bx+8,by+12+k*lh);if(r[1])g.fillText(r[1],bx+(r[0].length>7?92:70),by+12+k*lh)})
}
function bindChart(){
  const cv=$('azCv');let drag=null;
  const pos=e=>{const r=cv.getBoundingClientRect();return{x:e.clientX-r.left,y:e.clientY-r.top}};
  const idx=x=>{const G=S._geom;if(!G)return null;return Math.max(G.a,Math.min(G.b-1,G.a+Math.floor((x-G.padL)/G.cw)))};
  let raf=0;const redraw=()=>{if(raf)return;raf=requestAnimationFrame(()=>{raf=0;draw()})};
  cv.addEventListener('pointerdown',e=>{if(!S.D)return;cv.setPointerCapture(e.pointerId);drag={x:e.clientX,end:S.end}});
  cv.addEventListener('pointermove',e=>{if(!S.D||!S._geom)return;const p=pos(e);if(drag&&e.buttons){const dx=e.clientX-drag.x;S.end=Math.round(drag.end-dx/S._geom.cw);S.hover={i:idx(p.x),y:p.y};redraw();return}S.hover={i:idx(p.x),y:p.y};redraw()});
  cv.addEventListener('pointerup',()=>{drag=null});cv.addEventListener('pointerleave',()=>{S.hover=null;redraw()});
  cv.addEventListener('wheel',e=>{if(!S.D||!S._geom)return;e.preventDefault();const G=S._geom,p=pos(e),N=S.D.chart.n,i=idx(p.x),f=(i-G.a)/S.n;const nn=Math.round(S.n*(e.deltaY>0?1.18:1/1.18));S.n=Math.max(20,Math.min(N,nn));const a=Math.round(i-f*S.n);S.end=Math.max(S.n,Math.min(N,a+S.n));redraw()},{passive:false});
  window.addEventListener('resize',()=>{if($('view-az').classList.contains('active'))redraw()});
}

/* ---------- 匯出 ---------- */
function fname(ext){const D=S.D;return D.symbol.id+'-'+(D.symbol.name||'')+'-技術基本面報告-'+D.keyLevels.asOf+'.'+ext}
function dl(name,text,type){const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([text],{type:type||'text/plain;charset=utf-8'}));a.download=name;document.body.appendChild(a);a.click();setTimeout(()=>{URL.revokeObjectURL(a.href);a.remove()},500)}
async function mdText(ai){
  const hd={};if(ai){hd['X-API-Key']=$('azKey').value.trim()}
  const r=await api('/api/v1/report?q='+encodeURIComponent(S.id)+(ai?'&ai=1':''),{headers:hd,timeout:ai?120000:60000});
  if(!r.body.ok)throw new Error((r.body.error&&r.body.error.message)||'報告產生失敗');return r.body.data}
function reportHtml(){
  const D=S.D,K=D.keyLevels;let png='';try{png=$('azCv').toDataURL('image/png')}catch(e){}
  const sec=(t,h)=>'<h2>'+t+'</h2>'+h;
  const css='body{font:14px/1.7 "Microsoft JhengHei",system-ui,sans-serif;color:#111;max-width:900px;margin:24px auto;padding:0 18px}h1{font-size:22px}h2{font-size:16px;border-bottom:1px solid #ccc;margin-top:22px;padding-bottom:3px}table{border-collapse:collapse;width:100%;font-size:12.5px}th,td{border:1px solid #ccc;padding:4px 8px;text-align:left}.az-chip,.az-sev{border:1px solid #aaa;border-radius:4px;padding:0 5px;font-size:11px;margin-right:4px}.xnote,.muted{color:#555;font-size:12px}img{max-width:100%}.az-case{border:1px solid #ccc;border-left:4px solid #888;padding:6px 10px;margin:6px 0}.az-case.bull{border-left-color:#0a8f6a}.az-case.bear{border-left-color:#c0392b}.az-tile{display:inline-block;border:1px solid #ccc;padding:4px 10px;margin:3px}.az-tile .k,.az-tile .s{font-size:11px;color:#555}.az-tile .v{font-weight:700}ul{margin:4px 0}@media print{body{margin:0}}';
  const body='<h1>'+esc(D.symbol.id+' '+(D.symbol.name||''))+' 技術面 × 基本面報告</h1><div class="xnote">產出 '+esc(D.generatedAt)+'｜資料期間 '+esc(D.period.start)+' ～ '+esc(D.period.end)+'（'+D.period.bars+' 根日 K）｜'+esc(D.disclaimer)+'</div>'
   +'<div>'+$('azTiles').innerHTML+'</div>'+(png?'<img src="'+png+'" alt="K 線圖">':'')
   +sec('多空情境',$('azScen').innerHTML)+sec('關鍵價位',$('azLevels').innerHTML)+sec('型態與波浪候選',$('azStruct').innerHTML)+sec('基本面',$('azFund').innerHTML)+sec('籌碼',$('azChips').innerHTML)+sec('風險',$('azRisks').innerHTML)+sec('資料來源與品質',$('azSrc').innerHTML);
  return '<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8"><title>'+esc(fname('html'))+'</title><style>'+css+'</style></head><body>'+body+'</body></html>';
}
function printReport(){
  const f=document.createElement('iframe');f.style.cssText='position:fixed;right:0;bottom:0;width:0;height:0;border:0';document.body.appendChild(f);
  f.contentDocument.open();f.contentDocument.write(reportHtml());f.contentDocument.close();
  setTimeout(()=>{try{f.contentWindow.focus();f.contentWindow.print()}catch(e){}setTimeout(()=>f.remove(),4000)},300)}
function guard(fn){return async()=>{if(!S.D)return;try{await fn()}catch(e){$('azMsg').innerHTML='<div class="az-err">'+esc(e.message)+'</div>'}}}

/* ---------- 初始化 ---------- */
function init(){
  if(!$('view-az'))return;
  bindChart();
  try{$('azSync').checked=localStorage.getItem('az_sync')!=='0'}catch(e){}
  $('azSync').onchange=()=>{try{localStorage.setItem('az_sync',$('azSync').checked?'1':'0')}catch(e){}applySync()};
  {const t=$('ticker');if(t)t.addEventListener('change',()=>{const q=$('azQ');if(q&&!S.busy&&(!q.value||q.value===S.id||q.dataset.auto==='1')){q.value=t.value.trim();q.dataset.auto='1'}});$('azQ').addEventListener('input',()=>{$('azQ').dataset.auto='0'})}
  $('azGo').onclick=()=>run();$('azQ').addEventListener('keydown',e=>{if(e.key==='Enter')run()});
  $('azMd').onclick=guard(async()=>{const d=await mdText(false);dl(fname('md'),d.markdown,'text/markdown;charset=utf-8')});
  $('azCopy').onclick=guard(async()=>{const d=await mdText(false);await navigator.clipboard.writeText(d.markdown);$('azMsg').innerHTML='<div class="progress">已複製 Markdown 報告。</div>'});
  $('azHtml').onclick=guard(async()=>dl(fname('html'),reportHtml(),'text/html;charset=utf-8'));
  $('azPrint').onclick=guard(async()=>printReport());
  $('azJson').onclick=guard(async()=>{const x=Object.assign({},S.D);delete x.chart;dl(fname('json'),JSON.stringify(x,null,1),'application/json')});
  try{$('azKey').value=sessionStorage.getItem('az_key')||''}catch(e){}
  $('azAi').onclick=guard(async()=>{const k=$('azKey').value.trim();if(!k){$('azAiOut').innerHTML='<div class="az-err">請先輸入你自己後端的 STOCK_API_KEY。</div>';return}
    try{sessionStorage.setItem('az_key',k)}catch(e){}$('azAiOut').innerHTML='<div class="progress">AI 敘述產生中，完成後會自動稽核數字…</div>';
    const d=await mdText(true);const a=d.audit||{checked:0,unverified:[]};
    $('azAiOut').innerHTML='<div class="az-aud">'+(a.unverified.length?'<span class="az-chip bad">數字稽核：'+a.unverified.length+' 個數字無法對應到程式計算結果（'+a.unverified.map(esc).join('、')+'），請勿採信</span>':'<span class="az-chip ok">數字稽核通過（檢查 '+a.checked+' 個數字）</span>')+'</div><div class="az-md" style="margin-top:8px">'+esc(d.markdown)+'</div>'});
  const tb=document.querySelector('.tab[data-tab="az"]');
  if(tb)tb.addEventListener('click',()=>{health();if(!$('azQ').value){try{$('azQ').value=($('ticker')&&$('ticker').value)||'2330'}catch(e){$('azQ').value='2330'}}setTimeout(draw,0)});
  window.AZ={state:S,run,draw,reportHtml,health,syncTo01};
}
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',init);else init();
})();
