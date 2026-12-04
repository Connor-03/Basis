import {drawChart, gainText, getTargets, projectionFor, provisionalBottom, layers, indicators, fmtDate, usd, approx, percent, GOLD, MINT, IRIS, UNDER, COST} from './crystal.js'
let app,quoteBox,OPTS={}
const SITE='https://bitcoin.connoraherne.com/crystal-ball/'
// your bitcoin's average cost, which Basis hands over (mountInto's opts.cost); the public page has none
const mine=()=>typeof OPTS==='object' && OPTS?OPTS.cost:null
function el(tag,className,content){
  const node=document.createElement(tag)
  if(className)node.className=className
  if(content!=null)node.textContent=content
  return node
}
function makeSelect(label,options,current,change){
  const holder=el('span','select-wrap'), select=el('select')
  select.setAttribute('aria-label',label)
  for(const [key,name] of options){
    const opt=el('option',null,name)
    opt.value=key;select.append(opt)
  }
  select.value=current;select.addEventListener('change',()=>change(select.value))
  holder.append(select);return holder
}
function swatch(label,color,type=''){
  const item=el('span'),sample=el('i','swatch '+type)
  sample.style.setProperty('--ink',color);item.append(sample,label);return item
}
function table(headings,rows){
  const wrap=el('div','table-scroll'),tbl=el('table'),head=tbl.createTHead().insertRow()
  for(const label of headings){const th=el('th',null,label);th.scope='col';head.append(th)}
  const body=tbl.createTBody()
  for(const cells of rows){const row=body.insertRow();for(const value of cells)row.insertCell().textContent=value??'Unavailable'}
  wrap.append(tbl);return wrap
}
function detail(title,contents){
  const details=el('details','evidence'),body=el('div','detail-body')
  body.append(...contents);details.append(el('summary',null,title),body);return details
}
function rangeText(q,format){
  return q?.lo!=null && q?.hi!=null ? `${format(q.lo)} – ${format(q.hi)}` : 'Unavailable'
}
function forecastSummary(d){
  const section=el('div','forecasts')
  for(const q of getTargets(d)){
    const target=el('section','target'),readout=el('div','readout')
    target.style.setProperty('--ink',q.color)
    const observed=q.key==='top'?d.top_era?.top:provisionalBottom(d)
    const dateValue=observed?.date || q.date?.mid
    const date=el('time',null,fmtDate(dateValue))
    if(dateValue)date.dateTime=dateValue
    readout.append(el('strong',null,observed?usd(observed.price):q.fixed?usd(q.v):approx(q.v)),date)
    target.append(el('h3',null,observed?`The ${q.key} · provisional`:q.title),readout)
    if(observed)target.append(el('p',null,`${q.fixed?'Model-confirmed daily low':'Model median'} ${approx(q.v)} on ${fmtDate(q.date?.mid)}.`))
    if(q.fixed){
      target.append(el('p',null,`Observed low after the ${fmtDate(d.now.top)} peak.`))
    }else{
      target.append(el('p',null,`Price range ${rangeText(q.price,approx)}`),
        el('p',null,`Timing window ${rangeText(q.date,fmtDate)}`))
    }
    if(mine()?.avg>0 && q.v>0)target.append(el('p','mine',gainText(mine(),q.v).replace(' · ',' at '+approx(q.v)+': ')))
    if(q.key==='top' && d.top_era?.high){
      const high=d.top_era.high
      target.append(el('p',null,`Highest reading in the top era was ${usd(high.price)} on ${fmtDate(high.date)}.`))
    }
    section.append(target)
  }
  return section
}
function interpretation(d){
  const n=d.now,p=el('p','interpretation'),rows=d.signals?.bottom?.rows||[],era=d.bottom_era
  p.append(el('strong',null,(provisionalBottom(d)?'Provisional bottom':n.bottom_set?'Confirmed cycle bottom':era?.entered?'Bottom era':d.phase?.label||'Cycle reading')+'. '))
  if(era?.low && (!n.bottom_set || provisionalBottom(d))){
    p.append(`The lowest price observed inside the era was ${usd(era.low.price)} on ${fmtDate(era.low.date)}. `)
    if(era.bottom)p.append(`After the exit on ${fmtDate(era.exited.slice(0,10))}, the provisional bottom stands at ${usd(era.bottom.price)} on ${fmtDate(era.bottom.date)}. `)
  }
  if(n.low && n.low_price){
    const candidate=n.low===d.as_of && d.spot?'lowest observed price':'lowest daily close'
    p.append(n.bottom_set?`The model marks ${usd(n.low_price)} on ${fmtDate(n.low)} as the cycle bottom. `:
      `The ${candidate} across the whole decline was ${usd(n.low_price)} on ${fmtDate(n.low)}. `)
    if(!n.bottom_set){
      const window=d.questions.bottom_date?.crowd
      if(window && d.as_of>window.hi)p.append('The model’s timing window has passed. ')
      else if(window && d.as_of>window.mid && d.as_of<=window.hi)p.append(`The median bottom date has passed, and the timing window runs through ${fmtDate(window.hi)}. `)
    }
    if(!n.bottom_set && rows.length)p.append(`${rows.filter(r=>r.met).length} of ${rows.length} indicators currently meet their historical bottom thresholds. `)
  }
  const w=weeksText(d)
  if(w)p.append(w+' ')
  if(n.halving)p.append(`The ${n.halving_est?'estimated ':''}next halving is ${fmtDate(n.halving)}.`)
  return p
}
// price against its 200-week average, lined up with every weekly close since the first full average
function weeksText(d){
  const w=d.weeks200
  if(!w || w.now==null || !w.weeks)return ''
  const gap=Math.abs(w.now*100).toFixed(1),since=fmtDate(w.since,{month:'short',year:'numeric'})
  let text=`Bitcoin is ${gap}% ${w.now<0?'under':'over'} its 200-week average (${usd(w.w200)}). `
  if(w.now<0 && w.share<.1){
    text+=`Since ${since}, ${w.lower?`only ${w.lower} of ${w.weeks} weekly closes were lower`:`no weekly close of ${w.weeks} was lower`}`
    if(w.lower)text+=w.lower_from===w.lower_to?`, the week of ${fmtDate(w.lower_from)}`:`, all between ${fmtDate(w.lower_from)} and ${fmtDate(w.lower_to)}${w.lower_event?', '+w.lower_event:''}`
    text+=`: the bottom ${Math.max(w.share*100,.1).toFixed(1)}% of readings.`
    if(w.lowest)text+=` The deepest was ${Math.abs(w.lowest.gap*100).toFixed(1)}% under, the week of ${fmtDate(w.lowest.date)}.`
  }else text+=`${w.lower} of ${w.weeks} weekly closes since ${since} were lower.`
  return text
}
function forecastEvidence(d){
  const contents=el('div')
  const options=[['bottom_price','Bottom price'],['bottom_date','Bottom timing'],['top_price','Following top price'],['top_date','Following top timing'],['fair','Fair value today']]
  function draw(key){
    const q=d.questions[key],isDate=q?.kind==='date',fmt=isDate?fmtDate:approx
    if(!q){contents.replaceChildren(el('p',null,'No models available.'));return}
    const describe=r=>isDate?`${r.err>0?'+':''}${r.err} days`:percent(r.err)
    const summary=q.crowd?`Median ${fmt(q.crowd.mid)} across ${q.crowd.n} active rules. `:''
    const weighted=q.weighted?`Weighted by historical error, the median is ${fmt(q.weighted.mid)}. `:''
    const record=q.record?.length?`In historical replays the median missed by ${q.record.map(r=>`${describe(r)} in ${r.cycle}`).join(' and ')}.`:''
    contents.replaceChildren(el('p',null,summary+weighted+record),table(['Model','Estimate','Basis'],(q.takes||[]).map(t=>[t.name,t.v==null?'Inactive':fmt(t.v),t.why||t.how])))
  }
  draw(options[0][0])
  return detail('Forecast models and replay results',[makeSelect('Forecast to inspect',options,options[0][0],draw),contents])
}
function records(d){
  const rows=d.cycles.map((c,i)=>{
    const next=d.cycles[i+1]
    return [c.halving.slice(0,4),`${usd(c.top_price)} · ${fmtDate(c.top)}`,
      `${usd(c.bottom_price)} · ${fmtDate(c.bottom)}${c.bottom_set?'':' (so far)'}`,
      percent(c.bottom_price/c.top_price-1),`${c.bottom_i-c.top_i}`,next?`${(next.top_price/c.bottom_price).toFixed(1)}×`:'Pending']
  })
  return detail('Cycle performance by halving',[table(['Halving','Peak','Low after peak','Peak to low','Days to low','Low to following peak'],rows)])
}
function signals(d){
  const out=el('div')
  function show(key){
    const set=d.signals?.[key];if(!set){out.replaceChildren(el('p',null,'No readings available.'));return}
    const format=(row,v)=>v==null?'Unavailable':row.unit==='band'?(d.rainbow?.names[v]||String(v)):Number(v).toFixed(2)+(row.unit==='x'?'×':'')
    out.replaceChildren(table(['Indicator',...set.cycles.map(c=>c.slice(0,4)),'Latest','Threshold met'],set.rows.map(r=>[
      r.label,...r.then.map(v=>format(r,v)),format(r,r.now),r.now==null?'Unavailable':r.met?'Yes':'No'
    ])))
  }
  show('bottom')
  return detail('Signals at past bottoms and tops',[makeSelect('Compare indicator thresholds',[['bottom','At past bottoms'],['top','At past tops']],'bottom',show),out])
}
function pathMethod(d){
  const result=projectionFor(d),files=el('p','sources')
  const link=(name,url)=>{const a=el('a',null,name);a.href=url;return a}
  files.append(link('View the generator',SITE+'cycle-path.mjs'),' · ',link('Download the input snapshot',SITE+'data.json'))
  const content=[
    el('p',null,'The generator reads completed Bitcoin recoveries from trough to following peak. It aligns each recovery at its trough, halving and peak, then samples 129 positions. Each sample is its share of that cycle’s total log-price gain.'),
    el('p',null,'At each position it finds the median across cycles. It selects the single recovery with the smallest average distance from those medians. The remaining portion of that recovery supplies the rallies and pullbacks. Its log-price moves are scaled to connect the latest quote to the model’s top price and date.'),
    el('p',null,'If the model still puts the bottom ahead, the generator first uses the same selection rule on completed peak-to-bottom declines. When no halving date falls between a bottom and its following top, it aligns that recovery by elapsed time alone.')
  ]
  for(const leg of result.legs){
    content.push(el('p',null,`Selected ${leg.source} from ${leg.compared.length} completed paths (${leg.compared.join(', ')}).`))
  }
  if(result.reason)content.push(el('p',null,result.reason))
  content.push(el('p',null,'The endpoint is an input to this scenario. The timing and size of individual swings are illustrative.'),files,
    el('code',null,'node cycle-path.mjs data.json'))
  return detail('How the projected path is built',content)
}
function methodology(d){
  const source=el('p','sources')
  const link=(label,url)=>{const a=el('a',null,label);a.href=url;return a}
  source.append('Historical price and network data come from ',link('Coin Metrics','https://coinmetrics.io/community-network-data/'),
    ', spot quotes from ',link('Coinbase','https://www.coinbase.com/price/bitcoin'),', and coin days destroyed from ',
    link('ChainExposed','https://chainexposed.com/BDD.html'),' and ',link('bitcoin-data.com','https://bitcoin-data.com/'),
    `. Block data come from ${d.mining?.diff_source==='node'?(OPTS.node||'the site’s Bitcoin node'):'mempool.space'}.`)
  return detail('Data and methodology',[
    el('p',null,'Each era locks its price and date boundaries on the first observed entry. The chart checks daily closes and hourly spot samples. When price exits the window or its dates end, the highest reading inside the top era becomes the provisional top. A later higher reading replaces it. The bottom era follows the same rule using lows. On first use, earlier dates are checked against daily closes.'),
    el('p',null,'The engine selects the highest daily price in the first two years after a halving. It tracks the lowest price from that peak to the next halving. It marks a bottom once price doubles from the low or the next halving arrives. A spot quote can update the current day before it closes.'),
    el('p',null,'Price and date forecasts take separate medians of the active rules. Each shaded window combines their ranges. Four or more estimates use the middle 50% of readings. Smaller groups show the full spread. These ranges measure disagreement among models. They carry no assigned probability.'),
    el('p',null,'The rules draw on up to three completed cycles, and many share the same price history. Historical replays use the information available at the time. Positive replay errors mean the estimate was higher or later than the outcome.'),
    el('p',null,'The 50, 100 and 200-week averages are means of that many weekly closes (Monday to Sunday, UTC), with the week in progress at the latest price, the way most charts draw them. The 200-week view compares each weekly close since May 2014, the first with 200 weeks behind it.'),
    el('p',null,'The logarithmic price axis gives equal vertical space to equal percentage moves. Realized price uses the price at which coins last moved. The power law fits price to Bitcoin’s age, and Rainbow bands use Blockchaincenter’s formula.'),
    source])
}
function mount(d){
  const state={mode:'price',range:'cycle',indicator:'mvrv',layers:new Set(),view:null,cost:mine()}
  const panel=el('section','instrument'),toolbar=el('div','toolbar'),modes=el('div','modes'),tools=el('div','tools')
  panel.setAttribute('aria-label','Bitcoin cycle analysis')
  modes.setAttribute('role','group');modes.setAttribute('aria-label','Chart view')
  const heading=el('div','plot-head'),title=el('h2'),legend=el('div','legend')
  heading.append(title,legend)
  const host=el('div','chart-shell');host.tabIndex=0;host.setAttribute('role','group')
  host.setAttribute('aria-label','Explore the chart with the left and right arrow keys. Hold Shift to move 30 days.')
  const caption=el('figcaption','caption');caption.id='chart-caption';host.setAttribute('aria-describedby',caption.id)
  const controls=el('div','inspect-controls'),zoomTools=el('div','zoom-tools')
  const action=(label,text,fn)=>{
    const b=el('button','tool',text);b.type='button';b.setAttribute('aria-label',label);b.title=label;b.onclick=fn;zoomTools.append(b);return b
  }
  let graph
  const zoomIn=action('Zoom in','+',()=>graph.zoom(.5))
  const zoomOut=action('Zoom out','−',()=>graph.zoom(2))
  const reset=action('Reset zoom','Reset',()=>setView(null))
  const earlier=action('Pan earlier','Earlier',()=>graph.pan(-1))
  const later=action('Pan later','Later',()=>graph.pan(1))
  function setView(view){state.view=view;render()}
  controls.append(el('span',null,'Hover to inspect · Click or tap to pin · Drag to zoom'),zoomTools)
  const figure=el('figure');figure.append(heading,host,controls,caption)
  const names=[['price','Cycle outlook'],['compare','Compare cycles'],['w200','200-week average'],['indicators','Indicators']]
  const buttons=names.map(([key,label])=>{
    const b=el('button',null,label);b.type='button';b.onclick=()=>{state.mode=key;refreshControls();setView(null)};modes.append(b);return b
  })
  const range=makeSelect('Time range',[['cycle','This cycle'],['drop','Since latest peak'],['all','All history']],state.range,v=>{state.range=v;setView(null)})
  const metric=makeSelect('Historical indicator',indicators,state.indicator,v=>{state.indicator=v;render()})
  const layerBox=el('div','layer-control'),toggle=el('button','tool','Layers'),menu=el('div','layer-menu')
  toggle.insertAdjacentHTML('afterbegin','<svg class="tool-icon" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.4" aria-hidden="true"><path d="m2 7 8-4 8 4-8 4zM2 11l8 4 8-4M2 15l8 4 8-4"/></svg>')
  toggle.type='button';menu.hidden=true;menu.id='chart-layers';toggle.setAttribute('aria-controls',menu.id)
  function menuOpen(open){menu.hidden=!open;toggle.setAttribute('aria-expanded',String(open))}
  menuOpen(false)
  toggle.onclick=()=>menuOpen(menu.hidden)
  for(const [key,label,color] of layers){
    const row=el('label'),check=el('input');check.type='checkbox'
    check.onchange=()=>{if(check.checked)state.layers.add(key);else state.layers.delete(key);render()}
    row.append(check,swatch(label,color));menu.append(row)
  }
  layerBox.append(toggle,menu)
  document.addEventListener('pointerdown',e=>{if(!layerBox.contains(e.target))menuOpen(false)})
  layerBox.addEventListener('focusout',e=>{if(!layerBox.contains(e.relatedTarget))menuOpen(false)})
  layerBox.addEventListener('keydown',e=>{if(e.key==='Escape'){menuOpen(false);toggle.focus()}})
  function refreshControls(){
    buttons.forEach((b,i)=>b.setAttribute('aria-pressed',String(names[i][0]===state.mode)))
    range.hidden=state.mode==='compare' || state.mode==='w200';metric.hidden=state.mode!=='indicators';layerBox.hidden=state.mode!=='price';menuOpen(false)
    tools.hidden=state.mode==='compare' || state.mode==='w200'
  }
  tools.append(metric,range,layerBox);toolbar.append(modes,tools)
  panel.append(toolbar,figure)
  const stamp=el('p','stamp')
  const dateTime=value=>new Date(value).toLocaleString('en-US',{month:'short',day:'numeric',year:'numeric',hour:'numeric',minute:'2-digit',timeZoneName:'short'})
  const evidence=el('div')
  app.replaceChildren(panel,evidence,stamp)
  function applySnapshot(next){
    if(next.now.top!==d.now.top)state.view=null
    d=next
    const quote=quoteBox,change=el('div','change')
    if(Number.isFinite(d.now.from_top))change.append(el('b',null,percent(d.now.from_top)),` from ${d.now.top.slice(0,4)} peak`)
    quote.replaceChildren(el('small',null,d.spot?'BTC / USD · Spot':'BTC / USD · Close'),el('strong',null,usd(d.price)),change)
    panel.querySelector('.forecasts')?.remove()
    panel.append(forecastSummary(d))
    const open=Array.from(evidence.querySelectorAll('details'),node=>node.open)
    const selects=Array.from(evidence.querySelectorAll('select'),node=>node.value)
    evidence.replaceChildren(interpretation(d),pathMethod(d),forecastEvidence(d),records(d),signals(d),methodology(d))
    evidence.querySelectorAll('details').forEach((node,i)=>{node.open=Boolean(open[i])})
    evidence.querySelectorAll('select').forEach((node,i)=>{if(selects[i]){node.value=selects[i];node.dispatchEvent(new Event('change'))}})
    stamp.textContent=`Daily data through ${fmtDate(d.cm_last)}. ${d.spot && d.spot_at?'Spot quote '+dateTime(d.spot_at*1000)+'. ':''}Built ${dateTime(d.built)}. Refreshes hourly.`
    render()
  }
  function render(){
    graph=drawChart(host,d,state,setView)
    zoomIn.disabled=!graph.canZoom;zoomOut.disabled=reset.disabled=!state.view
    earlier.hidden=later.hidden=!state.view
    earlier.disabled=!graph.canPanLeft;later.disabled=!graph.canPanRight
    if(state.mode==='price'){
      title.textContent='Bitcoin price & cycle targets'
      const hasEra=key=>graph.eras.some(item=>item.target.key===key)
      legend.replaceChildren(swatch('Bitcoin',GOLD),...(graph.projection.points.length?[swatch('Cycle-path estimate',IRIS,'replay')]:[]),
        ...(hasEra('bottom')?[swatch('Bottom era',MINT,'era')]:[]),...(hasEra('top')?[swatch('Top era',IRIS,'era')]:[]),
        ...(state.cost?.avg>0?[swatch('Your average cost',COST,'replay')]:[]),
        ...layers.filter(([key])=>state.layers.has(key)).map(([,name,color])=>swatch(name,color)))
      const recovery=graph.projection.legs.at(-1)
      caption.textContent=(recovery?`The dashed estimate follows the shape of the ${recovery.source.split(' to ').map(date=>date.slice(0,4)).join('–')} recovery. Its pullbacks illustrate one route to the top target. `:graph.projection.reason+' ')+
        'After price exits an era, the chart marks its observed high or low until a more extreme price replaces it.'
    }else if(state.mode==='w200'){
      title.textContent='Price against its 200-week average'
      legend.replaceChildren(swatch('Weekly close against the average',GOLD),swatch('Under the average',UNDER,'era'))
      caption.textContent='Each point is a weekly close (Monday to Sunday, UTC) against the mean of the last 200 weekly closes; the week in progress is at the latest price. Readings over +100% are drawn at +100%. '+weeksText(d)
    }else if(state.mode==='compare'){
      title.textContent='Performance from each cycle peak'
      legend.replaceChildren(...graph.lines.map(l=>swatch(l.name,l.color)))
      caption.textContent='Day zero is each cycle’s peak. The lines show percentage returns through the following peak, or through the latest quote for the current cycle.'
    }else{
      title.textContent=graph.unit
      legend.replaceChildren(swatch('Historical reading',GOLD))
      caption.textContent='Inspect daily readings along the timeline. Vertical halving markers put each reading in cycle context.'
    }
  }
  refreshControls();applySnapshot(d)
  let width=host.clientWidth
  new ResizeObserver(()=>{if(width!==host.clientWidth){width=host.clientWidth;render()}}).observe(host)
  return applySnapshot
}
// Basis: the page hands over the data (/api/crystal) and calls the returned function with each new reading
export function mountInto(root,quote,data,opts={}){app=root;quoteBox=quote;OPTS=opts;return mount(data)}
