import {generateCyclePath} from './cycle-path.js'

const projections=new WeakMap()
function projectionFor(data){
  if(!projections.has(data))projections.set(data,generateCyclePath(data))
  return projections.get(data)
}
const DAY = 86400000
const MINT = '#79dfc7', IRIS = '#c6aaff', GOLD = '#ffad58', UNDER = '#e47475', COST = '#a8e06e'
const GAP_CAP = 1
const cycleColors = ['#79a6ce', '#80cdbb', '#bc9be5', GOLD]
const time = d => d ? Date.parse(d + 'T00:00:00Z') : NaN
const valid = Number.isFinite
const positive = n => valid(n) && n > 0
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v))
const fmtDate = (d, options = {month:'short', day:'numeric', year:'numeric'}) => {
  const value = typeof d === 'string' ? time(d) : d
  return valid(value) ? new Date(value).toLocaleDateString('en-US', {...options, timeZone:'UTC'}) : 'Unavailable'
}
const usd = v => positive(v) ? v.toLocaleString('en-US', {style:'currency',currency:'USD',maximumFractionDigits:v<1?3:0}) : 'Unavailable'
const approx = v => positive(v) ? usd(Number(v.toPrecision(3))) : 'Unavailable'
const percent = v => valid(v) ? `${v>0?'+':''}${(v*100).toFixed(1)}%` : 'Unavailable'
const wholePercent = v => `${v>0?'+':''}${Math.round(v*100)}%`
const shortUSD = v => v >= 1e6 ? `$${+(v/1e6).toPrecision(3)}M` : v >= 1000 ? `$${+(v/1000).toPrecision(3)}k` : `$${+v.toPrecision(3)}`
const layers = [
  ['realized','Realized price','#86afdf'],['w200','200-week average','#dd9eba'],
  ['w100','100-week average','#9d98ad'],['w50','50-week average','#e07a5f'],
  ['terminal','Terminal price','#c68ae7'],['balanced','Balanced price','#7fc5ac'],
  ['cvdd','CVDD','#d0bf74'],['power','Power law','#92bee2'],['rainbow','Rainbow bands','#d58e96']
]
const OVERLAY_TAG = {realized:'Realized',w200:'200W',w100:'100W',w50:'50W',terminal:'Terminal',balanced:'Balanced',cvdd:'CVDD',power:'Power law'}
const indicators = [
  ['mvrv','Market / realized value'],['z','MVRV Z-score'],['puell','Puell multiple'],
  ['mayer','Mayer multiple'],['hash','30-day hash rate (EH/s)'],['diff','Difficulty (trillions)'],
  ['cmc_fg','Fear & Greed (CoinMarketCap)'],['alt_fg','Fear & Greed (alternative.me)']
]
const FEAR_GREED = {cmc_fg:'cmc',alt_fg:'alt'}
function svg(tag, attrs, content){
  const el=document.createElementNS('http://www.w3.org/2000/svg',tag)
  for(const [name,value] of Object.entries(attrs)) name==='style'?el.style.cssText=value:el.setAttribute(name,value)
  if(content != null) el.textContent=content
  return el
}
function extent(values, logarithmic){
  let lo=Infinity,hi=-Infinity
  for(const v of values) if(valid(v) && (!logarithmic || v>0)){lo=Math.min(lo,v);hi=Math.max(hi,v)}
  if(!valid(lo)) return logarithmic ? [1,10] : [0,1]
  if(logarithmic){const pad=Math.max(Math.log(hi/lo)*.12,.22);return [lo/Math.exp(pad),hi*Math.exp(pad)]}
  const pad=Math.max((hi-lo)*.12,.1);return [lo-pad,hi+pad]
}
function ticks(lo,hi,log){
  if(log){
    const ratio=hi/lo, list=[]
    const steps=ratio>300?[1]:ratio>35?[1,3]:ratio>8?[1,2,5]:[1,1.5,2,3,4,5,7.5]
    for(let e=Math.floor(Math.log10(lo));e<=Math.ceil(Math.log10(hi));e++){
      if(ratio>1e8 && e%2)continue
      for(const k of steps){const v=k*10**e;if(v>=lo&&v<=hi)list.push(v)}
    }
    if(list.length>=2)return list
  }
  const raw=(hi-lo)/5,mag=10**Math.floor(Math.log10(raw))
  const step=([1,2,2.5,5,10].find(x=>x*mag>=raw)||10)*mag
  const list=[]
  for(let i=Math.ceil(lo/step);i<=Math.floor(hi/step);i++)list.push(i*step)
  return list
}
function getTargets(d){
  return ['bottom','top'].map(key=>{
    const fixed=key==='bottom' && d.now.bottom_set
    const price=fixed?{mid:d.now.low_price}:d.questions[key+'_price']?.crowd
    const date=fixed?{mid:d.now.low}:d.questions[key+'_date']?.crowd
    return {key, fixed, price, date, t:time(date?.mid), v:price?.mid, color:key==='bottom'?MINT:IRIS,
      title:key==='top'?'Following top forecast':fixed?'Confirmed cycle bottom':'Cycle bottom forecast'}
  })
}
function provisionalBottom(d){
  const bottom=d.bottom_era?.bottom
  return bottom && (!d.now.bottom_set || bottom.price<d.now.low_price)?bottom:null
}
function eraWindow(target,era){
  if(era?.window)return era.window
  if(target.fixed || !target.date?.lo || !target.date?.hi || !positive(target.price?.lo) || !positive(target.price?.hi))return null
  return {start:target.date.lo,end:target.date.hi,lo:target.price.lo,hi:target.price.hi}
}
function dailyLine(d,key,from,to){
  const points=[],start=time(d.start), first=Math.max(0,Math.ceil((from-start)/DAY))
  const arr=d.series[key]||[], last=Math.min(arr.length-1,Math.floor((to-start)/DAY))
  for(let i=first;i<=last;i++){
    let v=arr[i]
    if(valid(v) && key==='hash') v/=1e6
    if(valid(v) && key==='diff') v/=1e12
    points.push([start+i*DAY,v])
  }
  return points
}
function calendarTicks(from,to,w){
  const list=[],span=(to-from)/DAY,spacing=span/Math.max(2,w/82)
  if(spacing<45){
    const step=([1,2,5,7,14,30,45].find(n=>n>=spacing)||45)*DAY
    for(let t=Math.ceil(from/step)*step;t<=to;t+=step)list.push([t,fmtDate(t,{month:'short',day:'numeric'})])
    return list
  }
  const months=[3,6,12,24,48,60,120].find(n=>n*30.44>=spacing)||120
  const dt=new Date(from)
  let m=dt.getUTCFullYear()*12+dt.getUTCMonth()
  for(m=Math.ceil(m/months)*months;;m+=months){
    const t=Date.UTC(Math.floor(m/12),m%12,1)
    if(t>to)break
    if(t>=from)list.push([t,months<12?fmtDate(t,{month:'short',year:'2-digit'}):String(new Date(t).getUTCFullYear())])
  }
  return list
}
function chartData(d,state){
  const now=time(d.as_of),targets=getTargets(d),full=time(d.start)
  const history=(d.cycles||[]).filter(c=>c.top && time(c.top)<=now)
  if(state.mode==='compare'){
    const lines=history.map((c,j)=>{
      const last=history[j+1]?.top_i??d.series.p.length-1
      const points=d.series.p.slice(c.top_i,last+1).map((v,i)=>[i,positive(v)&&positive(c.top_price)?v/c.top_price:null])
      return {name:`${c.top.slice(0,4)} peak`,color:j===history.length-1?GOLD:cycleColors[j%3],points}
    })
    return {from:0,to:Math.max(30,...lines.map(l=>l.points.length-1)),log:true,lines,targets:[],events:[],now:d.now.days_since_top,
      domain:lines.flatMap(l=>l.points.map(p=>p[1])),axis:v=>percent(v-1),value:v=>percent(v-1),unit:'Return from peak',kind:'compare'}
  }
  const preceding=history.filter(c=>c.bottom_set && c.bottom && time(c.bottom)<time(d.now.top)).at(-1)
  const start=state.range==='all'?full:Math.max(full,time(preceding?.bottom) || now-4*365*DAY)
  const from=state.range==='drop' && d.now.top?time(d.now.top)-45*DAY:start
  if(state.mode==='w200'){
    const w=d.weeks200,rows=w?.series||[]
    const at=i=>rows.map(r=>[time(r[0]),r[i]])
    const gap=at(1),capped=gap.map(([t,v])=>[t,valid(v)?Math.min(v,GAP_CAP):v])
    const lo=gap.length?gap[0][0]:full
    const events=[]
    if(w?.lowest)events.push({t:time(w.lowest.date),v:w.lowest.gap,name:'Lowest weekly close',color:'#f4f1ec',side:1,up:false,
      date:fmtDate(w.lowest.date,{month:'short',year:'numeric'})+(w.lowest.event?', '+w.lowest.event:'')})
    return {from:lo,to:now+120*DAY,now,log:false,kind:'w200',targets:[],events,
      lines:[{name:'Against the 200-week average',color:GOLD,points:capped,raw:gap},
        {name:'Weekly close',points:at(2),hidden:true,fmt:usd},{name:'200-week average',points:at(3),hidden:true,fmt:usd}],
      domain:[...capped.map(p=>p[1]),0],axis:v=>v>=GAP_CAP?wholePercent(v)+'+':wholePercent(v),value:percent,unit:'Weekly close against its 200-week average'}
  }
  if(state.mode==='indicators'){
    const label=indicators.find(([k])=>k===state.indicator)[1]
    const points=dailyLine(d,state.indicator,full,now)
    // a fear and greed index sits on its 0 to 100 scale, with its extremes shaded and its lowest reading marked
    const fg=FEAR_GREED[state.indicator],sent=fg?d.sentiment?.[fg]:null,events=[]
    if(sent?.low)events.push({t:time(sent.low.date),v:sent.low.v,name:sent.record?'Record low':'Lowest',color:UNDER,side:-1,up:false})
    return {from:full,home:from,to:now,now,log:false,lines:[{points,color:GOLD,name:label}],targets:[],events,domain:points.map(p=>p[1]),
      fixedY:fg?[0,100]:null,zones:fg?[[0,25,UNDER,'EXTREME FEAR'],[75,100,MINT,'EXTREME GREED']]:null,
      axis:v=>String(+v.toPrecision(3)),value:v=>v.toLocaleString('en-US',{maximumFractionDigits:3}),unit:label,kind:'indicator'}
  }
  const ends=targets.flatMap(q=>[q.t,time(q.date?.hi)]).filter(valid)
  const activeEras=targets.map(target=>({target,era:d[target.key+'_era'],window:eraWindow(target,d[target.key+'_era'])}))
  const pastTops=(d.past_top_eras||[]).map(era=>({era,window:era.window,target:{key:'top',color:IRIS}}))
  const eras=[...pastTops,...activeEras].filter(item=>item.window)
  const to=Math.max(now+180*DAY,...ends,...eras.map(item=>time(item.window.end)))+155*DAY
  const price={name:'BTC / USD',color:GOLD,points:dailyLine(d,'p',full,now)}
  const lines=[],domain=price.points.filter(p=>p[0]>=from).map(p=>p[1])
  const models=[]
  const smoothModel=(start,fn)=>Array.from({length:721},(_,i)=>{const t=start+(to-start)*i/720;return [t,fn(t)]})
  for(const [key,name,color] of layers){
    if(!state.layers.has(key))continue
    if(key==='rainbow'){
      if(!d.rainbow)continue
      const rb=d.rainbow,zero=time(rb.zero)
      const curves=rb.lines.map(([a,b])=>smoothModel(Math.max(full,zero+DAY),t=>10**(a*Math.log((t-zero)/DAY+b)+rb.k)))
      models.push(...curves)
      continue
    }
    let points
    if(key==='power'){
      if(!d.power)continue
      points=smoothModel(Math.max(full,time(d.genesis)+DAY),t=>10**(d.power.a+d.power.b*Math.log10((t-time(d.genesis))/DAY)))
    }else points=dailyLine(d,key,full,now)
    domain.push(...points.filter(p=>p[0]>=from).map(p=>p[1]))
    lines.push({name,color,points,model:key==='power',overlay:key})
  }
  const cost=state.cost
  if(positive(cost?.avg)){
    lines.push({name:'Your average cost',color:COST,points:[[full,cost.avg],[to,cost.avg]],model:true,cost:true})
    domain.push(cost.avg)
  }
  const projection=projectionFor(d)
  if(projection.points.length){
    lines.push({name:'Cycle-path estimate',color:IRIS,points:projection.points,model:true,projection:true})
    domain.push(...projection.points.map(p=>p[1]))
  }
  for(const curve of models)domain.push(...curve.map(p=>p[1]))
  for(const q of targets)if(q.t>=from && q.t<=to && q.price)domain.push(q.v,q.price.lo,q.price.hi)
  const events=history.flatMap(c=>[
    {t:time(c.top),v:c.top_price,name:'Cycle peak',color:'#e6ded3',side:-1,up:true},
    ...(c.bottom_set?[{t:time(c.bottom),v:c.bottom_price,name:'Cycle bottom',color:MINT,side:1,up:false}]:[])
  ]).filter(e=>e.t>=full && e.t<=now && !(d.now.bottom_set && e.t===time(d.now.low)))
  // the lowest finished daily close: the era's when there is one (today's quote is not a close until the day ends)
  const lowClose=d.bottom_era?.close || (d.now.low && !(d.now.low===d.as_of && d.spot)?{date:d.now.low,price:d.now.low_price}:null)
  if(!d.now.bottom_set && lowClose)events.push({t:time(lowClose.date),v:lowClose.price,name:'Lowest close',color:'#e6ded3',side:-1,up:false,
    note:'Lowest daily close since the peak (Coin Metrics, end of day UTC).'})
  const era=d.bottom_era,provisional=provisionalBottom(d),reading=provisional || (!d.now.bottom_set && era?.low)
  if(reading){
    const t=time(reading.date)
    const duplicate=events.findIndex(e=>e.t===t && e.name==='Lowest close' && Math.abs(e.v-reading.price)<1)
    if(duplicate>=0)events.splice(duplicate,1)
    const note=provisional?'Provisional until a lower price is observed.':'Lowest price inside the bottom era.'
    events.push({t,v:reading.price,name:provisional?'The bottom':reading.source==='trade'?'Lowest trade':'Era low so far',color:MINT,side:-1,up:false,
      note:note+' '+({spot:'Spot quote.',trade:'Coinbase, from its hourly candles.',live:'Live, Coinbase.'}[reading.source]||'Daily close.')})
  }
  for(const item of eras){
    if(time(item.window.end)+DAY>from)domain.push(item.window.lo,item.window.hi)
    if(item.target.key!=='top')continue
    const high=item.era?.top || item.era?.high
    if(!high)continue
    const t=time(high.date),marked=Boolean(item.era.top)
    const duplicate=events.findIndex(e=>e.name==='Cycle peak' && e.t===t && Math.abs(e.v-high.price)<1)
    if(duplicate>=0)events.splice(duplicate,1)
    events.push({t,v:high.price,name:marked?'The top':'Era high so far',color:IRIS,side:1,up:true,
      note:(marked?'Provisional until a higher price is observed. ':'Highest observed price inside the top era. ')+(high.source==='spot'?'Hourly spot quote.':'Daily close.')})
  }
  for(const e of events)if(e.t>=from && e.t<=to)domain.push(e.v)
  const log=state.scale!=='linear'
  return {from:full,home:from,to,now,log,lines:[...lines,price],targets,events,models,eras,projection,domain,axis:shortUSD,value:usd,unit:log?'USD · logarithmic':'USD · linear',kind:'price'}
}
// what your bitcoin would be up or down at a price, from its average cost (and in dollars when the amount is known)
function gainText(cost,v){
  const g=v/cost.avg-1
  const usdGain=positive(cost.btc)?` (${g<0?'-':'+'}${usd(Math.abs(cost.btc*(v-cost.avg)))})`:''
  return `Your bitcoin · ${percent(g)}${usdGain}`
}
function paths(points,X,Y,defined){
  const segments=[]
  let segment=[]
  for(const [t,v] of points){
    if(defined(v)){segment.push([X(t),Y(v)]);continue}
    if(segment.length)segments.push(segment)
    segment=[]
  }
  if(segment.length)segments.push(segment)
  return segments.map(seg=>seg.map(([x,y],i)=>(i?'L':'M')+x.toFixed(1)+' '+y.toFixed(1)).join(''))
}
// the points of a line from just before a to just after b (it stays drawn to the edges), found by halving
function slice(points,a,b){
  if(!points.length)return points
  let i=0,j=points.length
  for(let lo=0,hi=points.length;lo<hi;){const m=(lo+hi)>>1;if(points[m][0]<a)lo=m+1;else hi=m;i=lo}
  for(let lo=i,hi=points.length;lo<hi;){const m=(lo+hi)>>1;if(points[m][0]<=b)lo=m+1;else hi=m;j=lo}
  return points.slice(Math.max(0,i-1),Math.min(points.length,j+1))
}
// a chart host's pointer handling, kept across redraws: a drag or pinch goes on while the chart is drawn again under it
const CONTROLS=new WeakMap()
function controls(host){
  let c=CONTROLS.get(host)
  if(c)return c
  c={api:null,change:null,gesture:null,pointers:new Map(),frame:0,next:undefined}
  for(const type of ['pointerdown','pointermove','pointerup','pointercancel','pointerleave','dblclick'])host.addEventListener(type,e=>c.api?.[type]?.(e))
  host.addEventListener('wheel',e=>c.api?.wheel?.(e),{passive:false})
  CONTROLS.set(host,c)
  return c
}
function drawChart(host,d,state,changeView){
  const graph=chartData(d,state)
  const ctl=controls(host)
  ctl.change=changeView
  const home=[graph.home??graph.from,graph.to]
  const [from,to]=state.view || home
  const {now,kind}=graph, W=Math.max(240,Math.floor(host.clientWidth)),mobile=W<620,H=mobile?330:Math.round(clamp(W*.32,370,480))
  const L=mobile?48:66,R=W-(mobile?7:19),T=32,B=H-35,plotW=R-L
  const unit=kind==='compare'?1:DAY
  const full=graph.to-graph.from,minSpan=Math.min(full,10*unit)
  // a view inside the data, at least minSpan wide; all of it once zoomed out that far
  const fit=(a,b)=>{
    const span=clamp(b-a,minSpan,full)
    if(span>=full)return [graph.from,graph.to]
    const start=clamp(a,graph.from,graph.to-span)
    return [start,start+span]
  }
  // draw again at most once a frame, whatever the wheel or a drag asks for in between
  const schedule=view=>{
    ctl.next=view
    if(!ctl.frame)ctl.frame=requestAnimationFrame(()=>{ctl.frame=0;const v=ctl.next;ctl.next=undefined;ctl.change(v)})
  }
  const current_view=()=>ctl.frame && ctl.next!==undefined?(ctl.next||home):[from,to]
  graph.zoom=(factor,anchor=(from+to)/2)=>{
    const [a,b]=current_view(),span=clamp((b-a)*factor,minSpan,full)
    schedule(fit(anchor-(anchor-a)/(b-a)*span,anchor-(anchor-a)/(b-a)*span+span))
  }
  graph.canZoom=to-from>minSpan
  graph.canPanLeft=from>graph.from
  graph.canPanRight=to<graph.to
  graph.pan=direction=>{const span=to-from;schedule(fit(from+direction*span/2,from+direction*span/2+span))}
  // the price axis fits what is in view (and its model windows, targets and marks), unless you stretched it
  const seen=[]
  for(const l of graph.lines)if(!l.hidden && !l.cost)for(const [,v] of slice(l.points,from,to))seen.push(v)
  if(kind==='price'){
    for(const curve of graph.models)for(const [,v] of slice(curve,from,to))seen.push(v)
    for(const q of graph.targets)if(q.t>=from && q.t<=to && q.price)seen.push(q.v,q.price.lo,q.price.hi)
    for(const item of graph.eras)if(time(item.window.start)<=to && time(item.window.end)+DAY>=from)seen.push(item.window.lo,item.window.hi)
    for(const e of graph.events)if(e.t>=from && e.t<=to)seen.push(e.v)
  }
  if(kind==='w200')seen.push(0)
  let [lo,hi]=extent(seen.some(v=>graph.log?positive(v):valid(v))?seen:graph.domain,graph.log)
  const transform=graph.log?Math.log:v=>v,untransform=graph.log?Math.exp:v=>v
  if(graph.fixedY && !state.yScale)[lo,hi]=graph.fixedY
  if(state.yScale && state.yScale!==1){
    const mid=(transform(lo)+transform(hi))/2,half=(transform(hi)-transform(lo))/2*state.yScale
    lo=untransform(mid-half);hi=untransform(mid+half)
  }
  const X=t=>L+(t-from)/(to-from)*plotW, Y=v=>B-(transform(v)-transform(lo))/(transform(hi)-transform(lo))*(B-T)
  const defined=graph.log?positive:valid
  const root=svg('svg',{viewBox:`0 0 ${W} ${H}`,height:H,role:'img','aria-label':kind==='price'?'Bitcoin price history, top and bottom eras, and a projected path based on past cycles':kind==='compare'?'Returns by days elapsed since each Bitcoin cycle peak':'Historical '+graph.unit})
  const add=(tag,attrs,content,parent=root)=>{const el=svg(tag,attrs,content);parent.append(el);return el}
  const line=(x1,y1,x2,y2,attrs={},parent=root)=>add('line',{x1,y1,x2,y2,...attrs},null,parent)
  const defs=add('defs',{}), clip=add('clipPath',{id:'plot-clip'},null,defs)
  add('rect',{x:L,y:T,width:plotW,height:B-T},null,clip)
  const grad=add('linearGradient',{id:'price-wash',x1:'0%',y1:'0%',x2:'0%',y2:'100%'},null,defs)
  add('stop',{offset:'0%','stop-color':GOLD,'stop-opacity':.19},null,grad)
  add('stop',{offset:'100%','stop-color':GOLD,'stop-opacity':.01},null,grad)
  const latestX=clamp(X(now),L,R)
  if(kind==='price')add('rect',{x:latestX,y:T,width:R-latestX,height:B-T,fill:'#b499ec','fill-opacity':.043})
  add('text',{x:L,y:17},graph.unit)
  if(kind==='price' && R-latestX>80)add('text',{x:R-2,y:17,'text-anchor':'end',class:'zone-label'},'FORECAST')
  for(const v of ticks(lo,hi,graph.log)){
    line(L,Y(v),R,Y(v),{class:'grid'})
    add('text',{x:L-8,y:Y(v)+4,'text-anchor':'end'},graph.axis(v))
  }
  const xt=kind==='compare'?ticks(from,to,false).map(v=>[v,`${Math.round(v)}d`]):calendarTicks(from,to,plotW)
  for(const [t,label] of xt)if(X(t)<R-12 && X(t)>L+3){
    line(X(t),T,X(t),B,{class:'grid',opacity:.65})
    add('text',{x:X(t),y:B+22,'text-anchor':'middle'},label)
  }
  line(L,B,R,B,{stroke:'#47414f'})
  const body=add('g',{'clip-path':'url(#plot-clip)'})
  for(const [a,b,color,label] of graph.zones||[]){
    add('rect',{x:L,y:Y(b),width:plotW,height:Math.max(0,Y(a)-Y(b)),fill:color,'fill-opacity':.1},null,body)
    add('text',{x:L+8,y:b>50?Y(b)+16:Y(a)-8,class:'zone-label'},label)          // left, clear of today's reading
  }
  if(kind==='price'){
    const shades=['#e47475','#e99167','#e8b975','#dccd85','#c2d19c','#94cbb1','#72bcc3','#7f9fc7','#a18fcf']
    for(let j=1;j<graph.models.length;j++){
      const a=slice(graph.models[j-1],from,to),b=slice(graph.models[j],from,to)
      const path=paths([...a,...b.slice().reverse()],X,Y,positive)[0]
      if(path)add('path',{d:path+'Z',fill:shades[j-1],opacity:.16},null,body)
    }
  }
  const halvingDates=kind==='compare'?[]:[...new Set([...(d.halvings||[]),d.now.halving].filter(Boolean))]
  const labels=[],hotspots=[]
  function hotspot(t,rows,v){
    hotspots.push({t,rows,v})
    return {'data-inspect':hotspots.length-1}
  }
  let lastHalving=-Infinity
  for(const date of halvingDates){
    const x=X(time(date))
    if(x<L || x>R)continue
    const label=date===d.now.halving && d.now.halving_est?'Halving est.':'Halving'
    const hit=hotspot(time(date),[label==='Halving est.'?'Estimated next Bitcoin halving':'Bitcoin halving'])
    line(x,T,x,B,{stroke:'#9b91aa','stroke-dasharray':'3 6',opacity:.45},body)
    line(x,T,x,B,{stroke:'transparent','stroke-width':8,...hit},body)
    if(x-lastHalving>86 && (kind!=='price' || Math.abs(x-X(now))>50)){
      add('text',{x:clamp(x,L+31,R-35),y:B-8,'text-anchor':'middle',class:'annotation','style':'--ink:#aaa1b5;font:12px var(--mono)',...hit},label)
      const center=clamp(x,L+31,R-35)
      labels.push({l:center-label.length*3.8,r:center+label.length*3.8,t:B-21,b:B-4})
      lastHalving=x
    }
  }
  if(kind==='w200'){
    const gap=graph.lines[0].points.filter(([,v])=>valid(v))
    if(gap.length){
      const under=gap.map(([t,v])=>`${X(t).toFixed(1)} ${Y(Math.min(v,0)).toFixed(1)}`).join('L')
      add('path',{d:`M${X(gap[0][0]).toFixed(1)} ${Y(0).toFixed(1)}L${under}L${X(gap.at(-1)[0]).toFixed(1)} ${Y(0).toFixed(1)}Z`,fill:UNDER,'fill-opacity':.42},null,body)
    }
    line(L,Y(0),R,Y(0),{stroke:'#ddd5e3','stroke-width':1.2,opacity:.8},body)
    // the label goes under the line where the weeks around stay well over it
    const span=150*(to-from)/plotW
    let spot=null,best=-Infinity
    for(const [t] of gap){
      if(X(t)-75<L || X(t)+75>R)continue
      const near=gap.filter(([u])=>Math.abs(u-t)<=span/2).map(([,v])=>v)
      const floor=Math.min(...near)
      if(floor>best){best=floor;spot=t}
    }
    const lx=spot==null?L+80:X(spot)
    add('text',{x:lx,y:Y(0)+17,'text-anchor':'middle',class:'zone-label'},'200-WEEK AVERAGE')
    labels.push({l:lx-75,r:lx+75,t:Y(0)+4,b:Y(0)+22})
  }
  for(const l of graph.lines){
    if(l.hidden)continue
    const pts=slice(l.points,from,to),p=paths(pts,X,Y,defined)
    if(kind==='price' && l.name==='BTC / USD' && p.length===1){
      const first=pts.find(([t,v])=>defined(v)),last=pts.findLast(([t,v])=>defined(v))
      add('path',{d:`${p[0]}L${X(last[0])} ${B}L${X(first[0])} ${B}Z`,fill:'url(#price-wash)'},null,body)
    }
    add('path',{d:p.join(''),fill:'none',stroke:l.color,'stroke-width':l.color===GOLD || l.projection?2:1.5,'stroke-linejoin':'round','stroke-dasharray':l.model?'4 4':'none'},null,body)
    if(l.cost && Y(l.points[0][1])>T+14 && Y(l.points[0][1])<B-6){
      const y=Y(l.points[0][1]),text=`Your average cost ${shortUSD(l.points[0][1])}`
      add('text',{x:L+8,y:y-7,class:'annotation',style:`--ink:${COST};font-size:12px`},text)
      labels.push({l:L+4,r:L+12+text.length*6.6,t:y-20,b:y-2})
    }
  }
  if(now>=from && now<=to){
    line(X(now),T,X(now),B,{stroke:'#ddd5e3','stroke-dasharray':'3 5',opacity:.6},body)
    if(kind==='price' && (!mobile || X(now)-L>115))add('text',{x:X(now)-4,y:T+14,'text-anchor':'end'},'Latest')
  }
  function marker(t,v,color,diamond,hit){
    if(!defined(v) || !valid(t) || t<from || t>to)return
    const x=X(t),y=Y(v)
    if(diamond)add('path',{d:`M${x} ${y-5}l5 5 -5 5 -5 -5Z`,stroke:color,'stroke-width':2,fill:'#201c2a'})
    else add('circle',{cx:x,cy:y,r:3.6,stroke:color,'stroke-width':1.8,fill:'#211d26'})
    add('circle',{cx:x,cy:y,r:7,fill:'transparent',...hit})
  }
  function annotate(t,v,title,value,color,side,up,dateLabel='',hit={}){
    if(!defined(v) || !valid(t) || t<from || t>to)return
    const x=X(t),y=Y(v),width=Math.max(title.length*6.8,value.length*7.5,dateLabel.length*7.3)+3
    for(const direction of [side,-side]){
      for(const delta of [up?-30:31,up?-51:54,up?33:-30,up?56:-53]){
        const left=clamp(direction>0?x+12:x-width-12,L+1,R-width-1)
        const ty=clamp(y+delta,T+10,B-(dateLabel?42:28)),box={l:left-3,r:left+width+3,t:ty-13,b:ty+(dateLabel?34:19)}
        if(labels.some(o=>box.l<o.r+3 && box.r>o.l-3 && box.t<o.b+4 && box.b>o.t-4))continue
        labels.push(box)
        const right=left+width/2<x, anchor=right?'end':'start',tx=right?left+width:left
        line(x,y,tx,ty+(delta<0?7:-5),{stroke:color,opacity:.55,'stroke-width':1})
        add('text',{x:tx,y:ty,'text-anchor':anchor,class:'annotation',style:`--ink:${color}`,...hit},title)
        add('text',{x:tx,y:ty+16,'text-anchor':anchor,class:'annotation ann-value',style:`--ink:${color}`,...hit},value)
        if(dateLabel)add('text',{x:tx,y:ty+31,'text-anchor':anchor,class:'annotation ann-date',...hit},dateLabel)
        return
      }
    }
  }
  if(kind==='price'){
    for(const {target:q,era,window} of graph.eras){
      const start=time(window.start),end=time(window.end)+DAY
      const left=Math.max(from,start),right=Math.min(to,end)
      if(left>=right)continue
      const top=q.key==='top',title=top?'Top era':'Bottom era'
      const t=clamp(valid(q.t)?q.t:(left+right)/2,left,right)
      const rows=[title,`${usd(window.lo)} – ${usd(window.hi)}`,`${fmtDate(start)} – ${fmtDate(window.end)}`]
      const extreme=top?era?.high:era?.low
      if(extreme)rows.push(`Era ${top?'high':'low'} · ${usd(extreme.price)} on ${fmtDate(extreme.date)}`)
      const hit=hotspot(null,rows)
      add('rect',{x:X(left),y:Y(window.hi),width:Math.max(.7,X(right)-X(left)),height:Math.max(.7,Y(window.lo)-Y(window.hi)),
        fill:q.color,'fill-opacity':.20,stroke:q.color,'stroke-width':1.2,...hit},null,body)
      const medianInside=!q.fixed && q.t>=start && q.t<end && q.v>=window.lo && q.v<=window.hi
      annotate(t,top?window.hi:window.lo,title,medianInside?'Average Est. '+shortUSD(q.v):'',q.color,top?-1:1,top,top&&medianInside?fmtDate(q.t,{month:'short',year:'numeric'}):'',hit)
    }
    for(const q of graph.targets){
      if(!valid(q.t) || !positive(q.v) || q.t<from || q.t>to)continue
      const window=eraWindow(q,d[q.key+'_era'])
      const rows=[`${q.title} · ${q.fixed?usd(q.v):approx(q.v)}`]
      if(!q.fixed)rows.push(`${approx(q.price.lo)} – ${approx(q.price.hi)}`,`${fmtDate(q.date.lo)} – ${fmtDate(q.date.hi)}`)
      const hit=hotspot(q.t,rows,q.v)
      const label=q.fixed?(provisionalBottom(d)?'Confirmed daily low':'The bottom'):q.key==='top'?'Following top':'Bottom estimate'
      if(q.fixed || !window || q.t<time(window.start) || q.t>=time(window.end)+DAY || q.v<window.lo || q.v>window.hi)annotate(q.t,q.v,label,q.fixed?usd(q.v):approx(q.v),q.color,q.key==='top'?-1:1,q.key==='top',fmtDate(q.t,{month:'short',year:'numeric'}),hit)
      marker(q.t,q.v,q.color,!q.fixed,hit)
      const cost=state.cost
      if(q.key==='top' && positive(cost?.avg)){
        const g=q.v/cost.avg-1
        annotate(q.t,q.v,'Your bitcoin',percent(g),COST,-1,false,positive(cost.btc)?`${g<0?'-':'+'}${usd(Math.abs(cost.btc*(q.v-cost.avg)))}`:'',hit)
      }
    }
    for(const e of graph.events.slice().reverse()){
      const hit=hotspot(e.t,[`${e.name} · ${usd(e.v)}`,e.note].filter(Boolean),e.v)
      marker(e.t,e.v,e.color,false,hit)
      if(!mobile || state.range!=='all' || ['The bottom','The top','Lowest close','Lowest trade','Era low so far','Era high so far'].includes(e.name))annotate(e.t,e.v,e.name,shortUSD(e.v),e.color,e.side,e.up,'',hit)
    }
    if(positive(d.price) && now>=from && now<=to){
      add('circle',{cx:X(now),cy:Y(d.price),r:8,fill:GOLD,opacity:.16})
      add('circle',{cx:X(now),cy:Y(d.price),r:3.8,fill:GOLD,stroke:'#271d16','stroke-width':1.4,...hotspot(now,[d.spot?'Latest spot quote':'Latest daily close'],d.price)})
    }
    // each overlay named with today's value just right of the latest price, so every line on the chart says what it is
    if(now>=from && now<=to && R-X(now)>70){
      const x=X(now)+9,tags=[]
      for(const l of graph.lines){
        if(!l.overlay || l.overlay==='rainbow')continue
        const v=valueAt(l.points,now)
        if(defined(v))tags.push({y:Y(v)+4,text:`${OVERLAY_TAG[l.overlay]||l.name} ${shortUSD(v)}`,color:l.color})
      }
      tags.sort((a,b)=>a.y-b.y)
      let prev=-Infinity
      for(const tag of tags){
        const w=tag.text.length*6.9+6
        for(let y=Math.max(tag.y,prev+15),k=0;k<6;k++,y+=15){
          const box={l:x-2,r:x+w,t:y-12,b:y+3}
          if(y>B-4 || y<T+10 || labels.some(o=>box.l<o.r && box.r>o.l && box.t<o.b && box.b>o.t))continue
          add('text',{x,y,class:'endtag',style:`--ink:${tag.color}`},tag.text)
          labels.push(box);prev=y;break
        }
      }
    }
  }
  if(kind==='indicator'){
    for(const e of graph.events){
      const hit=hotspot(e.t,[`${e.name} · ${graph.value(e.v)}`],e.v)
      marker(e.t,e.v,e.color,false,hit)
      annotate(e.t,e.v,e.name,graph.value(e.v),e.color,e.side,e.up,fmtDate(e.t),hit)
    }
  }
  if(kind==='w200'){
    const last=graph.lines[0].points.at(-1)
    if(last && valid(last[1])){                          // today first, so its label wins any crowding
      const hit=hotspot(last[0],['Now, the week in progress'],last[1])
      add('circle',{cx:X(last[0]),cy:Y(last[1]),r:8,fill:GOLD,opacity:.16})
      add('circle',{cx:X(last[0]),cy:Y(last[1]),r:3.8,fill:GOLD,stroke:'#271d16','stroke-width':1.4,...hit})
      annotate(last[0],last[1],'Now',percent(graph.lines[0].raw.at(-1)[1]),GOLD,-1,false,'',hit)
    }
    for(const e of graph.events){
      const hit=hotspot(e.t,[`${e.name} · ${percent(e.v)}`,e.date].filter(Boolean),e.v)
      marker(e.t,e.v,e.color,false,hit)
      annotate(e.t,e.v,mobile?'Lowest':e.name,percent(e.v),e.color,e.side,e.up,mobile?'':e.date,hit)
    }
  }
  const overlay=add('g',{'pointer-events':'none'})
  const selection=add('rect',{y:T,height:B-T,fill:IRIS,'fill-opacity':.15,stroke:IRIS,visibility:'hidden'},null,overlay)
  const cross=line(L,T,L,B,{stroke:'#dad5df',opacity:.65,visibility:'hidden','stroke-dasharray':'2 3'},overlay)
  const hline=line(L,T,R,T,{stroke:'#dad5df',opacity:.5,visibility:'hidden','stroke-dasharray':'2 3'},overlay)
  const dots=add('g',{},null,overlay)
  // the crosshair's price on the price axis and its date on the time axis
  const axisTag=()=>{const g=add('g',{visibility:'hidden',class:'axis-tag'},null,overlay);return {g,box:add('rect',{rx:4,height:20},null,g),text:add('text',{},'',g)}}
  const yTag=axisTag(),xTag=axisTag()
  function tag(t,x,y,text,anchor){
    t.text.textContent=text
    const w=text.length*7.2+12,left=anchor==='end'?x-w:anchor==='middle'?clamp(x-w/2,L,R-w):x
    t.box.setAttribute('x',left);t.box.setAttribute('y',y);t.box.setAttribute('width',w)
    t.text.setAttribute('x',left+w/2);t.text.setAttribute('y',y+14);t.text.setAttribute('text-anchor','middle')
    t.g.setAttribute('visibility','visible')
  }
  const valueAtY=y=>untransform(transform(lo)+(B-y)/(B-T)*(transform(hi)-transform(lo)))
  const tip=document.createElement('div');tip.className='chart-tip';tip.hidden=true
  const live=document.createElement('span');live.className='sr';live.setAttribute('aria-live','polite')
  let current=clamp(valid(now)?now:from,from,to), pinned=false, activeHit=null
  const snap=t=>clamp(Math.round(t/unit)*unit,from,to)
  const atX=x=>snap(from+(clamp(x,L,R)-L)/plotW*(to-from))
  function clear(){
    pinned=false;tip.hidden=true;dots.replaceChildren()
    for(const el of [cross,hline,yTag.g,xTag.g])el.setAttribute('visibility','hidden')
  }
  function valueAt(points,t){
    if(!points.length || t<points[0][0] || t>points.at(-1)[0])return null
    let a=0,b=points.length-1
    while(b-a>1){const m=(a+b)>>1;if(points[m][0]<=t)a=m;else b=m}
    return (t-points[a][0]<=points[b][0]-t?points[a]:points[b])[1]
  }
  function inspect(t,hit=null,pointerY=null){
    current=clamp(hit?.t??t,from,to);activeHit=hit
    const x=X(current), title=kind==='compare'?`Day ${Math.round(current)} after peak`:fmtDate(current)
    const rows=hit?[...hit.rows]:[]
    dots.replaceChildren()
    let price=null
    for(const l of graph.lines){
      const v=valueAt(l.points,current)
      if(!defined(v))continue
      rows.push(`${l.name} · ${(l.fmt||graph.value)(l.raw?valueAt(l.raw,current):v)}`)
      if(l.name==='BTC / USD' || (l.projection && current>now))price=v
      if(!l.hidden)add('circle',{cx:x,cy:Y(v),r:3.3,fill:l.color,stroke:'#181620','stroke-width':1.4},null,dots)
    }
    const cost=state.cost,mark=hit && defined(hit.v) && kind==='price'?hit.v:price
    if(kind==='price' && positive(cost?.avg) && positive(mark))rows.push(gainText(cost,mark))
    if(hit && defined(hit.v))add('circle',{cx:x,cy:Y(hit.v),r:6,stroke:'#f4f1ec','stroke-width':1.5,fill:'none'},null,dots)
    if(graph.models?.length && pointerY!=null){
      const values=graph.models.map(curve=>valueAt(curve,current))
      const band=values.findIndex((v,j)=>j>0 && positive(v) && positive(values[j-1]) && pointerY>=Y(values[j-1]) && pointerY<=Y(v))
      if(band>0)rows.push(`Rainbow band · ${usd(values[band])} – ${usd(values[band-1])}`)
    }
    if(!rows.length)rows.push(kind==='price' && current>now?'No observed price':'No reading')
    const nodes=[title,...rows].map((str,i)=>{const el=document.createElement(i?'span':'strong');el.textContent=str;return el})
    if(pinned){const note=document.createElement('small');note.textContent='Pinned';nodes.push(note)}
    tip.replaceChildren(...nodes);tip.hidden=false
    tip.style.left=`${clamp(x+12+tip.offsetWidth<=W?x+12:x-tip.offsetWidth-12,2,W-tip.offsetWidth-2)}px`
    tip.style.top=`${clamp((pointerY??T)-tip.offsetHeight/2,T+3,Math.max(T+3,B-tip.offsetHeight))}px`
    cross.setAttribute('x1',x);cross.setAttribute('x2',x);cross.setAttribute('visibility','visible')
    tag(xTag,x,B+5,kind==='compare'?`Day ${Math.round(current)}`:fmtDate(current,{month:'short',day:'numeric',year:'2-digit'}),'middle')
    if(pointerY!=null && pointerY>=T && pointerY<=B && !pinned){
      hline.setAttribute('y1',pointerY);hline.setAttribute('y2',pointerY);hline.setAttribute('visibility','visible')
      tag(yTag,L-4,pointerY-10,(graph.fmtAxis||graph.value)(valueAtY(pointerY)),'end')
    }else{hline.setAttribute('visibility','hidden');yTag.g.setAttribute('visibility','hidden')}
    return [title,...rows].join('. ')
  }
  function locationOf(e){
    const rect=root.getBoundingClientRect()
    const x=(e.clientX-rect.left)*W/rect.width,y=(e.clientY-rect.top)*H/rect.height
    const id=e.target.closest?.('[data-inspect]')?.getAttribute('data-inspect')
    return {x,y,t:atX(x),hit:id==null?null:hotspots[Number(id)],inside:x>=L && x<=R && y>=T && y<=B,axis:x<L && y>=T && y<=B,
      px:rect.width/W}
  }
  function show(p){return inspect(p.t,p.hit,p.y)}
  // a drag pans, a shift-drag picks a range to zoom to, a drag on the price axis stretches it, two fingers pinch; a
  // gesture keeps its starting view and pointer, so it carries on across the redraws it causes
  const yStretch=v=>{state.yScale=clamp(v,.05,20);schedule(state.view||null)}
  const pinch=()=>{const [a,b]=[...ctl.pointers.values()];return {d:Math.hypot(a.x-b.x,a.y-b.y)||1,x:(a.x+b.x)/2}}
  ctl.api={
    pointerdown(e){
      const p=locationOf(e)
      if(e.pointerType==='mouse' && e.button!==0)return
      if(!p.inside && !p.hit && !p.axis)return
      ctl.pointers.set(e.pointerId,{x:e.clientX,y:e.clientY})
      host.setPointerCapture?.(e.pointerId)
      host.focus({preventScroll:true})
      const view=current_view()
      if(ctl.pointers.size===2){
        const m=pinch(),rect=root.getBoundingClientRect()
        ctl.gesture={mode:'pinch',view,d:m.d,anchor:view[0]+((m.x-rect.left)*W/rect.width-L)/plotW*(view[1]-view[0])};clear();return
      }
      ctl.gesture={mode:p.axis?'axis':'press',id:e.pointerId,x:e.clientX,y:e.clientY,sx:p.x,view,shift:e.shiftKey,
        scale:state.yScale||1,start:p,plot:plotW*p.px}
    },
    pointermove(e){
      const g=ctl.gesture
      if(ctl.pointers.has(e.pointerId))ctl.pointers.set(e.pointerId,{x:e.clientX,y:e.clientY})
      if(!g){
        const p=locationOf(e)
        host.style.cursor=p.axis?'ns-resize':p.inside?'crosshair':''
        if(!pinned){if(p.inside || p.hit)show(p);else clear()}
        return
      }
      if(g.mode==='pinch'){
        if(ctl.pointers.size<2)return
        const m=pinch(),span=(g.view[1]-g.view[0])*g.d/m.d,rect=root.getBoundingClientRect()
        const at=((m.x-rect.left)*W/rect.width-L)/plotW
        schedule(fit(g.anchor-at*span,g.anchor-at*span+span));return
      }
      if(g.id!==e.pointerId)return
      const dx=e.clientX-g.x,dy=e.clientY-g.y
      if(g.mode==='axis'){yStretch(g.scale*Math.exp(dy*.006));return}
      if(g.mode==='press'){
        if(Math.hypot(dx,dy)<5)return
        g.mode=g.shift?'box':'pan';clear()
        if(g.mode==='pan')host.classList.add('panning')
      }
      if(g.mode==='pan'){
        const shift=-dx/g.plot*(g.view[1]-g.view[0])
        schedule(fit(g.view[0]+shift,g.view[1]+shift))
      }else if(g.mode==='box'){
        const end=clamp(locationOf(e).x,L,R)
        selection.setAttribute('visibility','visible')
        selection.setAttribute('x',Math.min(g.sx,end));selection.setAttribute('width',Math.abs(end-g.sx))
      }
    },
    pointerup(e){
      ctl.pointers.delete(e.pointerId)
      const g=ctl.gesture
      if(!g)return
      if(g.mode==='pinch'){if(!ctl.pointers.size)ctl.gesture=null;return}
      if(g.id!==e.pointerId)return
      ctl.gesture=null;host.classList.remove('panning')
      selection.setAttribute('visibility','hidden')
      if(g.mode==='box'){
        const a=g.view[0]+(clamp(g.sx,L,R)-L)/plotW*(g.view[1]-g.view[0]),b=g.view[0]+(clamp(locationOf(e).x,L,R)-L)/plotW*(g.view[1]-g.view[0])
        schedule(fit(Math.min(a,b),Math.max(a,b)));return
      }
      if(g.mode!=='press')return
      const start=g.start
      const same=pinned && current===(start.hit?.t??start.t) && activeHit===start.hit
      if(same){clear();return}
      pinned=true;live.textContent=show(start)
    },
    pointercancel(e){
      ctl.pointers.delete(e.pointerId)
      if(!ctl.pointers.size){ctl.gesture=null;host.classList.remove('panning')}
      selection.setAttribute('visibility','hidden');if(!pinned)clear()
    },
    pointerleave(){if(!ctl.gesture && !pinned)clear()},
    // a double click puts the view back where the range starts it, and the price axis back to fitting it
    dblclick(e){
      const p=locationOf(e)
      if(p.axis){state.yScale=null;schedule(state.view||null);return}
      if(p.inside){state.yScale=null;schedule(null)}
    },
    // the wheel zooms around the pointer; sideways (a trackpad swipe, or shift) it pans; over the price axis it stretches it
    wheel(e){
      const p=locationOf(e)
      if(!p.inside && !p.axis)return
      e.preventDefault()
      const k=e.deltaMode===1?16:e.deltaMode===2?400:1,dx=e.deltaX*k,dy=e.deltaY*k
      if(p.axis){yStretch((state.yScale||1)*Math.exp(dy*.002));return}
      const [a,b]=current_view(),span=b-a
      if(e.shiftKey || Math.abs(dx)>Math.abs(dy)){
        const move=(e.shiftKey && !dx?dy:dx)/(plotW*p.px)*span
        schedule(fit(a+move,b+move));return
      }
      const factor=Math.exp(dy*(e.ctrlKey?.01:.0016)),next=clamp(span*factor,minSpan,full)
      const anchor=a+(clamp(p.x,L,R)-L)/plotW*span
      schedule(fit(anchor-(anchor-a)/span*next,anchor-(anchor-a)/span*next+next))
    }
  }
  // keys: arrows walk the crosshair (shift: 30 at a time), + and - zoom, 0 resets, Enter pins, Escape lets go
  host.onkeydown=e=>{
    if(e.key==='Escape'){clear();return}
    if(['+','=','-','0'].includes(e.key)){
      e.preventDefault()
      if(e.key==='0'){state.yScale=null;schedule(null)}else graph.zoom(e.key==='-'?2:.5,current)
      return
    }
    if(e.key==='Enter' || e.key===' '){
      e.preventDefault()
      if(pinned)clear();else{pinned=true;live.textContent=inspect(current,activeHit)}
      return
    }
    if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return
    e.preventDefault()
    const t=e.key==='Home'?from:e.key==='End'?to:current+(e.key==='ArrowLeft'?-1:1)*unit*(e.shiftKey?30:1)
    const hit=hotspots.find(h=>h.t===t && valid(h.v)) || hotspots.find(h=>h.t===t)
    live.textContent=inspect(t,hit)
  }
  host.onblur=()=>{if(!ctl.gesture)clear()}
  host.replaceChildren(root,tip,live)
  return graph
}
export {drawChart, gainText, getTargets, projectionFor, provisionalBottom, layers, indicators, fmtDate, usd, approx, percent, time, DAY, GOLD, MINT, IRIS, UNDER, COST, cycleColors}

