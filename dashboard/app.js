'use strict'
const $=id=>document.getElementById(id)
const paths={
 Overview:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
 Orders:'M4 7h16l1 14H3z M8 10V6a4 4 0 018 0v4',
 Expenses:'M3 6h18v13H3z M3 6l14-4v4 M21 11h-6v4h6',
 Refunds:'M9 4L3 10l6 6 M4 10h11a6 6 0 010 12h-4',
 Ledger:'M5 3h15v18H5z M9 3v18 M12 8h5 M12 12h5',
 sales:'M3 17l6-6 4 4 8-10 M14 5h7v7',
 profit:'M4 20v-7 M11 20V8 M18 20V3',
 download:'M12 3v12 M7 10l5 5 5-5 M4 16v5h16v-5',
 refresh:'M4 10a8 8 0 0114-4l2 3 M20 4v5h-5 M20 14a8 8 0 01-14 4l-2-3 M4 20v-5h5',
 info:'M12 11v6 M12 7v.5 M22 12a10 10 0 11-20 0 10 10 0 0120 0'
}
function icon(key){return `<svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[key]}"/></svg>`}
const escapeHtml=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))
const php=v=>v==null?'Unknown':(v<0?'−':'')+'₱'+(Math.abs(v)/100).toLocaleString('en-PH',{minimumFractionDigits:2,maximumFractionDigits:2})
const day=s=>new Date(s+'T00:00:00Z'), iso=d=>d.toISOString().slice(0,10), shift=(s,n)=>iso(new Date(+day(s)+n*86400000))
const nice=(s,long=false)=>s?day(s).toLocaleDateString('en-US',{month:long?'long':'short',day:'numeric',year:long?'numeric':undefined,timeZone:'UTC'}):'—'
const methods=['GCash','Maya','MariBank','Bank transfer','PayPal','Cash','Other']
const showMethod=v=>methods.find(m=>m.toLowerCase()===v.toLowerCase())||v
const types={sale:'Sale',expense:'Expense',refund:'Refund'}
const isPending=r=>r.status!=='delivered'&&r.status!=='recorded'
const counted=r=>!r.excluded&&!isPending(r)&&r.amount!=null
const incomplete=r=>counted(r)&&r.kind==='sale'&&r.cost==null
const sum=(list,f=r=>r.amount)=>list.reduce((s,r)=>s+(f(r)||0),0)
const token=location.hash.slice(1)||sessionStorage.getItem('amaya-access')
if(location.hash){sessionStorage.setItem('amaya-access',token);history.replaceState(null,'',location.pathname)}
let state,page='Overview',offset=0,filtered=[],period=[],bounds=[],busy=false,timer
async function api(data,guild){
 const response=await fetch('/api',{method:data?'POST':'GET',headers:{'Authorization':'Bearer '+token,'Content-Type':'application/json','X-Shop':guild||''},body:data?JSON.stringify(data):undefined})
 if(response.status===401){location.replace('/');throw Error('Sign in again.')}
 const result=await response.json()
 if(!response.ok)throw Error(result.error||'Could not connect.')
 return result
}
function toast(msg){clearTimeout(timer);$('toast').textContent=msg;$('toast').hidden=false;timer=setTimeout(()=>$('toast').hidden=true,2800)}
async function reload(guild=state?.guild){
 if(busy)return
 busy=true
 try{
  const result=await api(null,guild)
  if(!state||state.guild!==result.guild){offset=0;$('query').value='';$('filter').value='all'}
  state=result
  $('error').hidden=true
  render()
 }catch(err){$('error').hidden=false;$('error').textContent=err.message+' If Chim is offline, keep the dashboard window open or reopen Open-Amaya.cmd.';$('sync').textContent='Disconnected'}
 finally{busy=false}
}
function dates(){
 const end=state.today,start=end.slice(0,7)+'-01'
 switch($('range').value){
 case 'today':return [end,end]
 case 'month':return [start,end]
 case 'last':{const last=shift(start,-1);return [last.slice(0,7)+'-01',last]}
 case 'year':return [end.slice(0,4)+'-01-01',end]
 case 'all':return [state.entries.at(-1)?.date||end,end]
 case 'custom':return [$('from').value||start,$('to').value||end]
 default:return [shift(end,-6),end]
 }
}
function go(next,filter='all'){
 page=next;offset=0;$('query').value='';$('filter').value=filter;render();window.scrollTo(0,0)
}
function render(){
 if(!state)return
 $('date').textContent=nice(state.today,true)+'  ·  Manila'
 $('heading').textContent=page
 $('sync').textContent='Synced '+new Date().toLocaleTimeString('en-US',{hour:'numeric',minute:'2-digit'})
 $('shopSelect').innerHTML=state.groups.length>1?`<select aria-label="Select Discord server">${state.groups.map(g=>`<option ${g===state.guild?'selected':''}>${escapeHtml(g)}</option>`).join('')}</select>`:''
 if($('shopSelect').firstChild)$('shopSelect').firstChild.onchange=e=>reload(e.target.value)
 bounds=dates()
 $('custom').hidden=$('range').value!=='custom'
 period=state.entries.filter(r=>r.date>=bounds[0]&&r.date<=bounds[1])
 const active=period.filter(counted),sales=active.filter(r=>r.kind==='sale'),expenses=active.filter(r=>r.kind==='expense'),refunds=active.filter(r=>r.kind==='refund')
 const missing=sales.filter(incomplete).length, gross=sum(sales),repaid=sum(refunds),net=gross-repaid,cost=sum(sales,r=>r.cost),spent=sum(expenses),profit=net-cost-spent
 document.querySelectorAll('[data-page]').forEach(b=>{
  const k=b.dataset.page;b.classList.toggle('active',k===page)
  b.innerHTML=icon(k)+k+(k==='Orders'&&missing?`<b>${missing}</b>`:'')
 })
 const metric=(k,label,amount,desc)=>`<div class="metric"><div><span class="badge">${icon(k)}</span>${label}</div><strong>${php(amount)}</strong><small>${desc}</small></div>`
 const stats=metric('sales','Net revenue',net,sales.length+' sales · after refunds')+metric('Expenses','Expenses',cost+spent,php(cost)+' order costs')+metric('profit',missing?'Est. profit':'Net profit',profit,missing?'Missing '+missing+' order cost'+(missing>1?'s':''):net>0?(profit/net*100).toFixed(1)+'% margin':'Revenue less expenses')+metric('Refunds','Refunds',repaid,refunds.length+' refund'+(refunds.length===1?'':'s'))
 $('overview').innerHTML=`<div class="stats">${stats}</div>`+
 (bounds[0]>bounds[1]?'<div class="notice">Choose an end date after the start date.</div>':'')+
 (missing&&page==='Overview'?`<button class="notice" id="review">${icon('info')} ${missing} sale${missing===1?' is':'s are'} missing costs. Profit includes only costs entered so far.<strong>Review costs →</strong></button>`:'')+
 (page==='Overview'?`<div class="graphs">${chart(active)}${payments(sales,gross)}</div>`:'')
 if($('review'))$('review').onclick=()=>go('Orders','missing')
 $('see').hidden=page!=='Overview';$('filters').hidden=page==='Overview'
 $('listTitle').textContent=({Overview:'Recent activity',Orders:'All sales & orders',Expenses:'Shop expenses',Refunds:'Refund history',Ledger:'All transactions'})[page]
 table()
}
const palette=['#e484a2','#987ec1','#eac064','#75b9ab','#93b6e3','#db976d','#d9a8db']
function payments(sales,gross){
 const by=Object.create(null)
 for(const r of sales){const method=showMethod(r.method);by[method]=(by[method]||0)+r.amount}
 const list=Object.entries(by).sort((a,b)=>b[1]-a[1])
 let p=0
 const stops=list.map(([,v],i)=>{const start=p;p+=v/gross*100;return palette[i%7]+' '+start+'% '+p+'%'}).join(',')
 return `<section class="panel"><h2>Payment methods</h2><small>Gross sales · ${php(gross)}</small><div class="breakdown"><div class="donut" style="background:${gross?'conic-gradient('+stops+')':'#f1edf0'}"><div><b>${sales.length}</b><small>sales</small></div></div><div class="methods">${list.map(([k,v],i)=>`<div><i style="background:${palette[i%7]}"></i><span>${escapeHtml(k)}</span><b>${php(v)}</b></div>`).join('')||'<small>No sales this period</small>'}</div></div></section>`
}
function chart(active){
 const [start,end]=bounds
 const count=Math.max(1,Math.round((day(end)-day(start))/86400000)+1),step=Math.ceil(count/7),buckets=[]
 for(let n=0;n<count;n+=step){
  const a=shift(start,n),b=shift(start,Math.min(n+step,count)-1)
  const within=active.filter(r=>r.date>=a&&r.date<=b)
  const income=sum(within.filter(r=>r.kind==='sale')),out=sum(within,r=>r.kind==='sale'?r.cost:r.amount)
  buckets.push({a,b,income,out})
 }
 const peak=Math.max(100,...buckets.flatMap(r=>[r.income,r.out]))/100
 const power=10**Math.floor(Math.log10(peak)),top=Math.ceil(peak/power*2)*power*50
 const ticks=[1,.75,.5,.25,0].map(t=>`<div class="tick">₱${(top*t/100).toLocaleString('en',{notation:'compact',maximumFractionDigits:1})}</div>`).join('')
 return `<section class="panel"><div class="bar"><h2>Money in & out</h2><div class="legend"><span><i style="background:#e484a2"></i>Sales</span><span><i style="background:#987ec1"></i>Costs & refunds</span></div></div><small>${nice(start)} – ${nice(end,true)}</small><div class="chart">${ticks}<div class="bars">${buckets.map(r=>{
 const label=nice(r.a)+(r.a!==r.b?' – '+nice(r.b):'')
 const caption=r.a===r.b?nice(r.a):r.a.slice(0,7)===r.b.slice(0,7)?nice(r.a)+'–'+Number(r.b.slice(-2)):nice(r.a)+'+'
 const tip=label+'&#10;Sales '+php(r.income)+'&#10;Out '+php(r.out)
 return `<div class="column" tabindex="0" aria-label="${tip}" data-tip="${tip}"><i style="${r.income?'':'display:none;'}height:${r.income/top*100}%;background:#e484a2"></i><i style="${r.out?'':'display:none;'}height:${r.out/top*100}%;background:#987ec1"></i><small>${caption}</small></div>`
 }).join('')}</div></div></section>`
}


function status(r){return r.excluded?'Excluded':isPending(r)?'Pending':r.amount==null?'No price':incomplete(r)?'Needs cost':r.status==='delivered'?'Delivered':'Recorded'}
function matches(r){
 if(page==='Orders'&&r.kind!=='sale'||page==='Expenses'&&r.kind!=='expense'||page==='Refunds'&&r.kind!=='refund')return false
 if(page==='Overview')return !r.excluded
 const q=$('query').value.toLowerCase().trim()
 if(![r.title,r.note,r.method,r.category,r.number?'#'+r.number:'',r.date].join(' ').toLowerCase().includes(q))return false
 switch($('filter').value){
 case 'missing':return incomplete(r)
 case 'active':return counted(r)
 case 'excluded':return r.excluded
 case 'pending':return !r.excluded&&isPending(r)
 default:return true
 }
}
function table(){
 if(!state)return
 filtered=period.filter(matches)
 const short=page==='Overview',pageSize=short?5:12
 if(offset>=filtered.length)offset=0
 const cols=['Item / entry','Date','Method','Status',...(short?[]:['Order cost']),'Amount']
 $('cols').innerHTML='<tr>'+cols.map(v=>'<th>'+v+'</th>').join('')+'</tr>'
 $('rows').innerHTML=filtered.slice(offset,offset+pageSize).map(r=>{
  const st=status(r),kind=r.excluded?'':isPending(r)||incomplete(r)?'pending':r.kind
  const title=escapeHtml(r.title),detail=r.number?'Chim #'+r.number+' · '+escapeHtml(r.qty):escapeHtml(r.category)
  return `<tr data-id="${r.id}"><td><button>${title}</button><small>${detail}</small></td><td>${nice(r.date, true)}</td><td>${escapeHtml(showMethod(r.method))}</td><td><span class="pill ${kind}">${st==='Recorded'?types[r.kind]:st}</span></td>${short?'':`<td>${r.kind==='sale'?r.cost==null?'—':php(r.cost):'—'}</td>`}<td class="${counted(r)?r.kind==='sale'?'positive':'negative':''}">${r.kind==='sale'?'':'−'}${php(r.amount)}</td></tr>`
 }).join('')||`<tr><td class="empty" colspan="${cols.length}">No matching entries. Check your filters or add an entry.</td></tr>`
 $('pages').innerHTML=short?'':`<span>${filtered.length} entries</span><div><button id="back" ${offset===0?'disabled':''}>Previous</button> <button id="next" ${offset+pageSize>=filtered.length?'disabled':''}>Next</button></div>`
 if(!short){
  $('back').onclick=()=>{offset-=pageSize;table()}
  $('next').onclick=()=>{offset+=pageSize;table()}
 }
}
function options(values,selected){return values.map(v=>`<option ${v===selected?'selected':''}>${escapeHtml(v)}</option>`).join('')}
function modal(title,body){
 $('modalTitle').textContent=title;$('inside').innerHTML=body
 if(!$('modal').open)$('modal').showModal()
}
function decimal(v){return v==null?'':(v/100).toFixed(2)}
function numeric(name,label,v,required=true){return `<label>${label}<input name="${name}" value="${decimal(v)}" inputmode="decimal" type="number" min="${required?'0.01':'0'}" max="999999999" step="0.01" placeholder="0.00" ${required?'required':''}></label>`}
function form(r=null,kind=r?.kind||'sale',parent=''){
 if(!state||busy)return
 const q=r?.id.startsWith('q-'),isSale=kind==='sale',isRefund=kind==='refund'
 let sales=state.entries.filter(s=>counted(s)&&s.kind==='sale')
 if(isRefund&&sales.length===0){modal('Refund','<p>Record a sale or mark the order delivered in Chim before adding a refund.</p><br><button id="newSale">Add sale</button>');$('newSale').onclick=()=>form();return}
 const original=r?.parent||parent||sales[0]?.id
 const categories=isSale?['Manual sale','Other income']:isRefund?['Refund']:['Supplies','Platform fees','Advertising','Subscriptions','Utilities','Shipping','Other']
 const typesMenu=`<label>Entry type<select id="type">${options(Object.values(types),types[kind])}</select></label>`
 const picker=`<label>Original sale<select name="parent" id="original">${sales.map(s=>`<option value="${s.id}" ${s.id===original?'selected':''}>${s.number?'#'+s.number:'Manual'} · ${escapeHtml(s.title)} · ${php(s.amount)} · ${s.date} · ${s.id.slice(-5)}</option>`).join('')}</select></label><small id="remaining"></small>`
 const base=q?`<article><h3>${escapeHtml(r.title)} · ${php(r.amount)}</h3><p>${nice(r.date,true)} · ${escapeHtml(showMethod(r.method))} · ${escapeHtml(r.status)}</p><small>Quantity · ${escapeHtml(r.qty)}. Order details sync from Chim.</small></article>`:
 `${isRefund?picker:''}<label>${isRefund?'Reason':isSale?'Item':'Expense name'}<input name="title" required maxlength="120" value="${escapeHtml(r?.title)}"></label>
 <div class="pair">${numeric('amount','Amount (₱)',r?.amount)}<label>Date<input name="date" required type="date" max="${state.today}" value="${r?.date||state.today}"></label></div>
 <div class="pair"><label>Payment method<select name="method">${options(methods,r?.method)}</select></label><label>Category<select name="category">${options(categories,r?.category)}</select></label></div>`
 const cost=isSale?numeric('cost','Total order cost incl. fees (₱)',r?.cost,false)+'<small>Use the full order cost. Leave blank if unknown, or enter 0 if free. Avoid logging this cost again as an expense.</small>':''
 modal(r?(q?'Chim order #'+r.number:'Edit '+types[kind].toLowerCase()):'Add entry',`<form id="entry">${r?'':typesMenu}${base}${cost}
 <label>Note (optional)<textarea rows="2" name="note" maxlength="500" placeholder="Keep account and payment details private">${escapeHtml(r?.note)}</textarea></label>
 <div id="validation" role="alert"></div>
 <div class="actions">${r?`<button type="button" class="plain" id="exclude">${r.excluded?'Restore':'Exclude'}</button>`:''}${r&&isSale&&counted(r)?'<button type="button" id="refund">Refund</button>':''}<button class="primary" type="submit">Save ${q?'changes':types[kind].toLowerCase()}</button></div></form>`)
 const el=$('entry'),id=r?.id||'m-'+crypto.randomUUID()
 if(!r)$('type').onchange=e=>form(null,Object.keys(types).find(k=>types[k]===e.target.value))
 if($('refund'))$('refund').onclick=()=>form(null,'refund',r.id)
 if(isRefund){
  const update=()=>{
   const row=sales.find(s=>s.id===$('original').value)
   const remaining=row.amount-sum(state.entries.filter(s=>s.parent===row.id&&!s.excluded&&s.id!==r?.id))
   $('remaining').textContent=php(remaining)+' available to refund'
   if(!r)el.elements.method.value=methods.includes(showMethod(row.method))?showMethod(row.method):'Other'
  }
  $('original').onchange=update;update()
 }
 async function save(exclude=false){
  if(busy)return
  const data=Object.fromEntries(new FormData(el))
  if(exclude)Object.assign(data,r)
  else for(const k of ['amount','cost'])if(k in data)data[k]=data[k]===''?null:Math.round(Number(data[k])*100)
  Object.assign(data,{id,guild:state.guild,rev:r?.rev||0,kind,excluded:exclude?!r.excluded:r?.excluded||false})
  busy=true
  try{
   state=await api(data)
   $('modal').close();$('error').hidden=true;render()
   toast(exclude?(r.excluded?'Restored':'Excluded from totals'):data.date&&(data.date<bounds[0]||data.date>bounds[1])?'Saved outside this date range':'Saved')
  }catch(err){$('validation').textContent=err.message}
  finally{busy=false}
 }
 el.onsubmit=e=>{e.preventDefault();save()}
 if(r)$('exclude').onclick=()=>save(true)
}
function download(){
 if(!state)return
 const entries=page==='Overview'?period:filtered
 const headers=['Date PHT','ID','Type','Description','Category','Payment','Status','Amount PHP','Order cost PHP','Net effect PHP','Refund of','Notes']
 const safe=x=>'"'+String(x??'').replace(/^[\s]*[=+\-@]/,a=>"'"+a).replaceAll('"','""')+'"'
 const lines=entries.map(r=>[r.date,r.id,r.kind,r.title,r.category,r.method,status(r),decimal(r.amount),decimal(r.cost),
 counted(r)?(r.kind==='sale'?r.amount-(r.cost||0):-r.amount)/100:0,r.parent,r.note].map(x=>typeof x==='number'?x.toFixed(2):safe(x)).join(','))
 const url=URL.createObjectURL(new Blob(['\ufeff'+headers.join(',')+'\r\n'+lines.join('\r\n')],{type:'text/csv;charset=utf-8'}))
 const a=document.createElement('a');a.href=url;a.download='amaya-'+page+'-'+bounds.join('-')+'.csv';a.click();setTimeout(()=>URL.revokeObjectURL(url),2000)
}
$('filter').innerHTML='<option value="all">All statuses</option><option value="active">Counted</option><option value="pending">Pending</option><option value="missing">Needs cost</option><option value="excluded">Excluded</option>'
$('refresh').innerHTML=icon('refresh');$('export').innerHTML=icon('download')
$('guide').innerHTML=icon('info')+'How it works'
$('guide').onclick=()=>modal('How your totals work',`<article>
<h3>Sales</h3><p>Chim orders enter sales when marked Delivered. They use the original queue date in Manila time and the full order price. Pending orders and entries without a price stay out of totals. Enter outside sales manually.</p>
<h3>Costs & expenses</h3><p>Click an order to record the full cost of that sale. Log other shop expenses separately. Exclude tests and mistakes. You can restore them with the Excluded filter.</p>
<h3>Profit</h3><p>Gross sales minus refunds, order costs and other expenses. Missing costs count as zero until you enter them. Refunds use their own dates. A refund does not reverse the original cost.</p>
<h3>Privacy & backup</h3><p>Only this PC can open the dashboard. Keep the session link private. For a backup, close the dashboard and Chim and copy amaya-ledger.db and bot.db together. CSV export reflects your current view and date range.</p></article>`)
$('close').onclick=()=>$('modal').close()
$('export').onclick=download
$('refresh').onclick=()=>reload()
$('add').onclick=()=>form(null,page==='Expenses'?'expense':page==='Refunds'?'refund':'sale')
$('see').onclick=()=>go('Ledger')
$('rows').onclick=e=>{const tr=e.target.closest('[data-id]');if(tr)form(state.entries.find(r=>r.id===tr.dataset.id))}
document.querySelectorAll('[data-page]').forEach(el=>el.onclick=()=>go(el.dataset.page))
for(const key of ['range','from','to'])$(key).onchange=()=>{
 if(!state)return
 if(key==='range'&&$('range').value==='custom'){[$('from').value,$('to').value]=bounds}
 offset=0;render()
}
for(const k of ['query','filter'])$(k).oninput=()=>{offset=0;table()}
reload()
setInterval(()=>{if(!document.hidden&&!$('modal').open&&!busy)reload()},60000)
