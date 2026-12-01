// Run on a saved public snapshot: node cycle-path.mjs data.json > projection.json
// The browser imports this same generator. Output points are [UTC milliseconds, USD].
// Inputs are the snapshot's daily prices, observed turns and halvings, latest quote,
// and independent model medians for the dates and prices of the next turns.
const DAY = 86_400_000
const INTERVALS = 128
const utc = date => date ? Date.parse(`${date}T00:00:00Z`) : NaN
const positive = value => Number.isFinite(value) && value > 0
const mix = (a,b,fraction) => a+(b-a)*fraction

// With a halving, each half of the phase axis describes one side of the halving.
function dateAtPhase(start,halving,end,phase){
  if(!halving)return mix(start,end,phase)
  return phase<=0.5 ? mix(start,halving,phase*2) : mix(halving,end,phase*2-1)
}
function phaseAtDate(start,halving,end,date){
  if(!halving)return (date-start)/(end-start)
  return date<=halving ? 0.5*(date-start)/(halving-start) : 0.5+0.5*(date-halving)/(end-halving)
}
function sample(values,index){
  const i=Math.floor(index),j=Math.ceil(index)
  return mix(values[i],values[j],index-i)
}
function historicalShape(closes,start,halving,end,label){
  if(!Number.isInteger(start) || !Number.isInteger(end) || start<0 || end<=start || end>=closes.length)return null
  const prices=closes.slice(start,end+1)
  if(!prices.every(positive))return null
  const logs=prices.map(Math.log),gain=logs.at(-1)-logs[0]
  if(!gain)return null
  const shape=Array.from({length:INTERVALS+1},(_,i)=>{
    const day=dateAtPhase(start,halving,end,i/INTERVALS)
    return (sample(logs,day-start)-logs[0])/gain
  })
  return {label,shape}
}
// Select a whole historical trajectory, preserving its own sequence of rallies and declines.
function representative(paths){
  const median=paths[0].shape.map((_,i)=>{
    const sorted=paths.map(p=>p.shape[i]).sort((a,b)=>a-b)
    const mid=Math.floor(sorted.length/2)
    return sorted.length%2?sorted[mid]:(sorted[mid-1]+sorted[mid])/2
  })
  const distance=p=>p.shape.reduce((sum,v,i)=>sum+Math.abs(v-median[i]),0)/median.length
  // Paths are chronological. An exact tie goes to the more recent cycle.
  return paths.reduce((best,p)=>distance(p)<=distance(best)?p:best)
}
function historicalPaths(d,decline,useHalving){
  const paths=[],cycles=d.cycles||[],asOf=utc(d.as_of)
  for(let j=0;j<cycles.length;j++){
    const c=cycles[j],next=cycles[j+1]
    if(!c.bottom_set || (!decline && !next))continue
    const start=decline?c.top_i:c.bottom_i,end=decline?c.bottom_i:next.top_i
    const lastDate=decline?c.bottom:next.top
    if(!(utc(lastDate)<=asOf))continue
    const halving=useHalving?next.halving_i:null
    if(useHalving && !(start<halving && halving<end))continue
    const label=`${decline?c.top:c.bottom} to ${lastDate}`
    const path=historicalShape(d.series.p,start,halving,end,label)
    if(path)paths.push(path)
  }
  return paths
}
function makeLeg(d,{start,halving,end,from,fromPrice,toPrice,decline}){
  if(!(start<=from && from<end) || !positive(fromPrice) || !positive(toPrice))return null
  const pool=historicalPaths(d,decline,Boolean(halving))
  if(!pool.length)return null
  const chosen=representative(pool)
  const progress=t=>sample(chosen.shape,INTERVALS*phaseAtDate(start,halving,end,t))
  const initial=progress(from),remaining=1-initial
  if(remaining<=1e-8)return null
  const points=[]
  // Fit the unused portion of the selected shape between the two price anchors.
  // log(P(t) / P_now) = log(P_target / P_now) * (shape(t) - initial) / (1 - initial).
  const gain=Math.log(toPrice/fromPrice)
  for(let t=from;t<=end;t+=DAY){
    const fraction=(progress(t)-initial)/remaining
    const estimate=fromPrice*Math.exp(gain*fraction)
    if(!positive(estimate))return null
    points.push([t,Number(estimate.toFixed(2))])
  }
  points[0][1]=fromPrice
  points.at(-1)[1]=toPrice
  return {points,source:chosen.label,compared:pool.map(p=>p.label),halvingAligned:Boolean(halving)}
}
function generateCyclePath(d){
  const empty=reason=>({points:[],legs:[],reason})
  const now=utc(d.as_of),top=d.questions?.top_price?.crowd?.mid,end=utc(d.questions?.top_date?.crowd?.mid)
  if(d.top_era?.top)return empty('The top era has already produced an observed top.')
  if(!(end>now) || !positive(d.price) || !positive(top))return empty('A future top date and price are needed.')
  if(top<=d.price)return empty('The latest price has reached the top price target.')
  const candidate=d.bottom_era?.bottom
  const observed=candidate && (!d.now.bottom_set || candidate.price<d.now.low_price)?candidate.date:null
  const confirmed=d.now.bottom_set?d.now.low:null
  const low=observed || confirmed || d.questions?.bottom_date?.crowd?.mid
  const bottom=utc(low),bottomPrice=d.questions?.bottom_price?.crowd?.mid
  if(!(bottom<end))return empty('A bottom date before the top target is needed.')
  const halving=[...(d.halvings||[]),d.now.halving].map(utc).filter(t=>bottom<t && t<end).sort((a,b)=>a-b)[0]
  const legs=[]
  let from=now,fromPrice=d.price
  if(bottom>now){
    if(!positive(bottomPrice) || bottomPrice>=fromPrice)return empty('The bottom target no longer describes a decline from the latest price.')
    const fall=makeLeg(d,{start:utc(d.now.top),halving:null,end:bottom,from,fromPrice,toPrice:bottomPrice,decline:true})
    if(!fall)return empty('No complete historical decline covers the remaining phase.')
    legs.push(fall);from=bottom;fromPrice=bottomPrice
  }
  const rise=makeLeg(d,{start:bottom,halving,end,from,fromPrice,toPrice:top,decline:false})
  if(!rise)return empty('No complete historical recovery covers the remaining phase.')
  legs.push(rise)
  return {
    points:legs.flatMap((leg,i)=>i?leg.points.slice(1):leg.points),
    legs:legs.map(({source,compared,halvingAligned})=>({source,compared,halvingAligned}))
  }
}
export {generateCyclePath}
if(typeof process!=='undefined' && process.versions?.node && process.argv[1]){
  const {pathToFileURL}=await import('node:url')
  if(import.meta.url===pathToFileURL(process.argv[1]).href){
    if(!process.argv[2])throw Error('Usage: node cycle-path.mjs data.json')
    const {readFile}=await import('node:fs/promises')
    const snapshot=JSON.parse(await readFile(process.argv[2],'utf8'))
    console.log(JSON.stringify(generateCyclePath(snapshot)))
  }
}

