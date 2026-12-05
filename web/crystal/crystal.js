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
  ['mayer','Mayer multiple'],['hash','30-day hash rate (EH/s)'],['diff','Difficulty (trillions)']
]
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
    const points=dailyLine(d,state.indicator,from,now)
    return {from,to:now,now,log:false,lines:[{points,color:GOLD,name:label}],targets:[],events:[],domain:points.map(p=>p[1]),
      axis:v=>String(+v.toPrecision(3)),value:v=>v.toLocaleString('en-US',{maximumFractionDigits:3}),unit:label,kind:'indicator'}
  }
  const ends=targets.flatMap(q=>[q.t,time(q.date?.hi)]).filter(valid)
  const activeEras=targets.map(target=>({target,era:d[target.key+'_era'],window:eraWindow(target,d[target.key+'_era'])}))
  const pastTops=(d.past_top_eras||[]).map(era=>({era,window:era.window,target:{key:'top',color:IRIS}}))
  const eras=[...pastTops,...activeEras].filter(item=>item.window)
  const to=Math.max(now+180*DAY,...ends,...eras.map(item=>time(item.window.end)))+155*DAY
  const price={name:'BTC / USD',color:GOLD,points:dailyLine(d,'p',from,now)}
  const lines=[],domain=price.points.map(p=>p[1])
  const models=[]
  const smoothModel=(start,fn)=>Array.from({length:241},(_,i)=>{const t=start+(to-start)*i/240;return [t,fn(t)]})
  for(const [key,name,color] of layers){
    if(!state.layers.has(key))continue
    if(key==='rainbow'){
      if(!d.rainbow)continue
      const rb=d.rainbow,zero=time(rb.zero)
      const curves=rb.lines.map(([a,b])=>smoothModel(Math.max(from,zero),t=>10**(a*Math.log((t-zero)/DAY+b)+rb.k)))
      models.push(...curves)
      continue
    }
    let points
    if(key==='power'){
      if(!d.power)continue
      points=smoothModel(from,t=>10**(d.power.a+d.power.b*Math.log10((t-time(d.genesis))/DAY)))
    }else points=dailyLine(d,key,from,now)
    domain.push(...points.map(p=>p[1]))
    lines.push({name,color,points,model:key==='power',overlay:key})
  }
  const cost=state.cost
  if(positive(cost?.avg)){
    lines.push({name:'Your average cost',color:COST,points:[[from,cost.avg],[to,cost.avg]],model:true,cost:true})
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
  ]).filter(e=>e.t>=from && e.t<=now && !(d.now.bottom_set && e.t===time(d.now.low)))
  if(!d.now.bottom_set && d.now.low)events.push({t:time(d.now.low),v:d.now.low_price,name:'Post-peak low',color:'#e6ded3',side:-1,up:false})
  const era=d.bottom_era,provisional=provisionalBottom(d),reading=provisional || (!d.now.bottom_set && era?.low)
  if(reading){
    const t=time(reading.date)
    const duplicate=events.findIndex(e=>e.t===t && e.name==='Post-peak low' && Math.abs(e.v-reading.price)<1)
    if(duplicate>=0)events.splice(duplicate,1)
    const note=provisional?'Provisional until a lower price is observed.':'Lowest observed price inside the bottom era.'
    events.push({t,v:reading.price,name:provisional?'The bottom':'Era low so far',color:MINT,side:-1,up:false,
      note:note+' '+(reading.source==='spot'?'Hourly spot quote.':'Daily close.')})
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
  return {from,to,now,log,lines:[...lines,price],targets,events,models,eras,projection,domain,axis:shortUSD,value:usd,unit:log?'USD · logarithmic':'USD · linear',kind:'price'}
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
function drawChart(host,d,state,changeView){
  const graph=chartData(d,state)
  const [from,to]=state.view || [graph.from,graph.to]
  const {now,kind}=graph, W=Math.max(240,Math.floor(host.clientWidth)),mobile=W<620,H=mobile?330:Math.round(clamp(W*.32,370,480))
  const L=mobile?48:66,R=W-(mobile?7:19),T=32,B=H-35,plotW=R-L
  const unit=kind==='compare'?1:DAY
  const minSpan=Math.min(graph.to-graph.from,14*unit)
  graph.zoom=(factor,anchor=(from+to)/2)=>{
    const span=clamp((to-from)*factor,minSpan,graph.to-graph.from)
    const start=clamp(anchor-(anchor-from)/(to-from)*span,graph.from,graph.to-span)
    changeView(span>=graph.to-graph.from?null:[start,start+span])
  }
  graph.canZoom=to-from>minSpan
  graph.canPanLeft=from>graph.from
  graph.canPanRight=to<graph.to
  graph.pan=direction=>{
    const span=to-from,start=clamp(from+direction*span/2,graph.from,graph.to-span)
    changeView([start,start+span])
  }
  const [lo,hi]=extent(graph.domain,graph.log)
  const transform=graph.log?Math.log:v=>v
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
  if(kind==='price'){
    const shades=['#e47475','#e99167','#e8b975','#dccd85','#c2d19c','#94cbb1','#72bcc3','#7f9fc7','#a18fcf']
    for(let j=1;j<graph.models.length;j++){
      const a=graph.models[j-1],b=graph.models[j]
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
    const p=paths(l.points,X,Y,defined)
    if(kind==='price' && l.name==='BTC / USD' && p.length===1){
      const first=l.points.find(([t,v])=>defined(v)),last=l.points.findLast(([t,v])=>defined(v))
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
      annotate(t,top?window.hi:window.lo,title,medianInside?'Est. '+shortUSD(q.v):'',q.color,top?-1:1,top,top&&medianInside?fmtDate(q.t,{month:'short',year:'numeric'}):'',hit)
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
      if(!mobile || state.range!=='all' || ['The bottom','The top','Post-peak low','Era low so far','Era high so far'].includes(e.name))annotate(e.t,e.v,e.name,shortUSD(e.v),e.color,e.side,e.up,'',hit)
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
  const dots=add('g',{},null,overlay)
  const tip=document.createElement('div');tip.className='chart-tip';tip.hidden=true
  const live=document.createElement('span');live.className='sr';live.setAttribute('aria-live','polite')
  let current=clamp(valid(now)?now:from,from,to), pinned=false, gesture=null, activeHit=null
  const snap=t=>clamp(Math.round(t/unit)*unit,from,to)
  const atX=x=>snap(from+(clamp(x,L,R)-L)/plotW*(to-from))
  function clear(){
    pinned=false;tip.hidden=true;dots.replaceChildren()
    cross.setAttribute('visibility','hidden')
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
    return [title,...rows].join('. ')
  }
  function locationOf(e){
    const rect=root.getBoundingClientRect()
    const x=(e.clientX-rect.left)*W/rect.width,y=(e.clientY-rect.top)*H/rect.height
    const id=e.target.closest?.('[data-inspect]')?.getAttribute('data-inspect')
    return {x,y,t:atX(x),hit:id==null?null:hotspots[Number(id)],inside:x>=L && x<=R && y>=T && y<=B}
  }
  function show(p){return inspect(p.t,p.hit,p.y)}
  root.addEventListener('pointermove',e=>{
    const p=locationOf(e)
    if(gesture){
      if(gesture.id!==e.pointerId)return
      const end=clamp(p.x,L,R)
      if(Math.abs(end-gesture.x)>8)gesture.drag=true
      if(gesture.drag){
        clear()
        selection.setAttribute('visibility','visible')
        selection.setAttribute('x',Math.min(gesture.x,end));selection.setAttribute('width',Math.abs(end-gesture.x))
      }
    }else if(!pinned){if(p.inside || p.hit)show(p);else clear()}
  })
  root.addEventListener('pointerdown',e=>{
    const p=locationOf(e)
    if(!e.isPrimary || e.button!==0 || (!p.inside && !p.hit))return
    gesture={...p,id:e.pointerId,drag:false}
    root.setPointerCapture(e.pointerId)
    host.focus({preventScroll:true})
  })
  root.addEventListener('pointerup',e=>{
    if(gesture?.id!==e.pointerId)return
    const start=gesture,p=locationOf(e)
    gesture=null
    selection.setAttribute('visibility','hidden')
    if(start.drag){
      const span=Math.min(to-from,Math.max(minSpan,Math.abs(start.t-p.t)))
      const left=clamp(Math.min(start.t,p.t),from,to-span)
      changeView([left,left+span]);return
    }
    const same=pinned && current===(start.hit?.t??start.t) && activeHit===start.hit
    if(same){clear();return}
    pinned=true;live.textContent=show(start)
  })
  root.addEventListener('pointercancel',()=>{gesture=null;selection.setAttribute('visibility','hidden');if(!pinned)clear()})
  root.addEventListener('pointerleave',()=>{if(!gesture && !pinned)clear()})
  root.addEventListener('wheel',e=>{
    if(!e.ctrlKey || !e.deltaY)return
    e.preventDefault();graph.zoom(e.deltaY<0?.7:1/.7,locationOf(e).t)
  },{passive:false})
  host.onkeydown=e=>{
    if(e.key==='Escape'){clear();return}
    if(['+','=','-','0'].includes(e.key)){
      e.preventDefault()
      if(e.key==='0')changeView(null);else graph.zoom(e.key==='-'?2:.5,current)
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
  host.onblur=clear
  host.replaceChildren(root,tip,live)
  return graph
}
export {drawChart, gainText, getTargets, projectionFor, provisionalBottom, layers, indicators, fmtDate, usd, approx, percent, time, DAY, GOLD, MINT, IRIS, UNDER, COST, cycleColors}

