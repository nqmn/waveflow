import React from 'react';
export type Datum={x:number,y:number};
export function asPoints(data:unknown):Datum[]{
 if(!Array.isArray(data))return [];
 return data.map((n,i)=>{
  if(Array.isArray(n))return{x:Number(n[0]),y:Number(n[1])};
  if(typeof n==='number')return{x:i,y:n};
  if(n&&typeof n==='object')return{x:Number(n.x??n.angle_deg??n.t_us??n.time_s??n.frequency_hz??n.frequency_Hz??n.frequency_MHz??n.index??n.i??i),y:Number(n.y??n.snr_dB??n.amplitude??n.power_dB??n.power_db??n.power??n.q??n.i??n.value)};
  return {x:i,y:NaN};
 }).filter(p=>Number.isFinite(p.x)&&Number.isFinite(p.y));
}
export function Plot({data,title,xLabel,yLabel,scatter=false,equalAxes=false}:{data:Datum[];title:string;xLabel:string;yLabel:string;scatter?:boolean;equalAxes?:boolean}){
 if(!data.length)return <div className="empty-state">Run a simulation to view {title.toLowerCase()}.</div>
 const w=equalAxes?340:600,h=equalAxes?340:195,pad=equalAxes?{l:48,r:10,t:10,b:48}:{l:59,r:20,t:13,b:38};
 const xs=data.map(v=>v.x),ys=data.map(v=>v.y);
 let loX=Math.min(...xs),hiX=Math.max(...xs),loY=Math.min(...ys),hiY=Math.max(...ys);if(loX===hiX){loX-=1;hiX+=1}if(loY===hiY){loY-=1;hiY+=1}
 if(equalAxes){const extent=Math.max(...xs.map(Math.abs),...ys.map(Math.abs))*1.05||1;loX=loY=-extent;hiX=hiY=extent;}
 const fx=(v:number)=>pad.l+(v-loX)/(hiX-loX)*(w-pad.l-pad.r),fy=(v:number)=>pad.t+(hiY-v)/(hiY-loY)*(h-pad.t-pad.b);
 const tick=(v:number)=>Math.abs(v)>=1e5||Math.abs(v)>0&&Math.abs(v)<.001?v.toExponential(1):Number(v.toPrecision(4)).toString();
 return <div className="plot"><div className="plot-title">{title}</div><svg viewBox={`0 0 ${w} ${h}`} role="img" aria-label={title}>
 {Array.from({length:5},(_,i)=>i).map(i=>{const t=i/4;const xx=fx(loX+t*(hiX-loX)),yy=fy(loY+t*(hiY-loY));return <g key={i}><line x1={xx} x2={xx} y1={pad.t} y2={h-pad.b} className="plot-grid"/><line y1={yy} y2={yy} x1={pad.l} x2={w-pad.r} className="plot-grid"/><text x={xx} y={h-pad.b+15} className="plot-tick" textAnchor="middle">{tick(loX+t*(hiX-loX))}</text><text x={pad.l-5} y={yy+3} className="plot-tick" textAnchor="end">{tick(loY+t*(hiY-loY))}</text></g>})}
 {scatter||data.length===1?data.map((p,i)=><circle key={i} cx={fx(p.x)} cy={fy(p.y)} r={2.4} fill="#24a8ba" opacity=".7"/>):<path d={data.map((p,i)=>`${i?'L':'M'}${fx(p.x)},${fy(p.y)}`).join(' ')} fill="none" stroke="#24a8ba" strokeWidth="1.9" strokeLinejoin="round"/>}
 <text x={(pad.l+w-pad.r)/2} y={h-5} textAnchor="middle" className="plot-tick">{xLabel}</text><text transform={`translate(13 ${(pad.t+h-pad.b)/2}) rotate(-90)`} textAnchor="middle" className="plot-tick">{yLabel}</text>
 </svg></div>
}
export function PhaseGrid({phases}:{phases:any}){
 const states=phases?.phase_grid?.phase_states??phases?.phase_states;
 const degrees=phases?.phase_grid?.quantized_deg??phases?.quantized_deg??[];
 const matrix=states??degrees;
 if(!Array.isArray(matrix)||!matrix.length||!Array.isArray(matrix[0]))return <div className="empty-state">Run RIS connect to compute a phase matrix.</div>;
 const bits=Number(phases.bits??2),levels=Math.max(2,Math.min(16,2**bits));
 const palette=Array.from({length:levels},(_,i)=>`hsl(${(215+i*360/levels)%360} 63% 53%)`);
 const state=(v:number)=>Math.max(0,Math.min(levels-1,Math.round(states?Number(v):((Number(v)%360+360)%360)*levels/360)%levels));
 return <div className="phase-display"><div><div className="plot-title">Quantized RIS phase matrix</div><small>{phases.ris_name} · {phases.grid_size??matrix.length} × {matrix[0].length} · {bits} bit</small><div className="phase-key">{palette.map((c,i)=><span key={i}><i style={{background:c}}/>{i} ({fmt(i*360/levels,1)}°)</span>)}</div></div><svg viewBox={`0 0 ${matrix[0].length*12} ${matrix.length*12}`} role="img" aria-label="Quantized RIS phase matrix">{matrix.map((row:any[],i:number)=>row.map((v,j)=><rect key={i+','+j} x={j*12} y={i*12} width={11} height={11} rx=".5" fill={palette[state(v)]}><title>{`Element ${i+1},${j+1}: state ${state(v)}, ${fmt(state(v)*360/levels,1)}°`}</title></rect>))}</svg></div>

}
export const fmt=(v:unknown,dec=2)=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(dec):v===null||v===undefined?'—':String(v);
export function DataTable({rows}:{rows:any[]}){
 if(!rows.length)return <div className="empty-state">No data returned.</div>;
 const keys=Array.from(new Set(rows.flatMap(r=>Object.keys(r||{})))).filter(k=>rows.some(r=>['string','number','boolean'].includes(typeof r?.[k])||Array.isArray(r?.[k]))).slice(0,12);
 return <div className="table-scroll"><table><thead><tr>{keys.map(k=><th key={k}>{k.replaceAll('_',' ')}</th>)}</tr></thead><tbody>{rows.map((r,i)=><tr key={i}>{keys.map(k=><td key={k}>{Array.isArray(r[k])?r[k].join(' → '):fmt(r[k],3)}</td>)}</tr>)}</tbody></table></div>;
}
