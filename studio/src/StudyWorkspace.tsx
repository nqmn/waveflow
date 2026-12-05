import React,{useState} from 'react';
import {Clock3,Download,FlaskConical,Plus,Trash2} from 'lucide-react';
import {type Component,type Project} from './model';
import {GraphTrace,type GraphRun} from './GraphResults';
import {Plot} from './Charts';
import {saveFile} from './Research';

type Scalar=string|number|boolean;
type Velocity=[number,number,number];
export type TemporalConfig={steps:number;dt_s:number;velocities_m_s:Record<string,Velocity>};
export type TemporalDraft={steps:string;dt_s:string;velocities:Record<string,[string,string,string]>};
type FactorDraft={node_id:string;field:string;values:string};
type MetricDraft={name:string;node_id:string;path:string};
export type ExperimentDraft={action:'graph-run'|'temporal-run';seeds:string;factors:FactorDraft[];metrics:MetricDraft[]};
export type ExperimentConfig={action:ExperimentDraft['action'];seeds:number[];factors:{node_id:string;field:string;values:Scalar[]}[];metrics:{name:string;node_id:string;path:(string|number)[]}[]};
type Tick={tick:number;time_s:number;seed:number;positions_m:Record<string,Velocity>;graph:GraphRun['graph'];result:Record<string,unknown>};
export type TemporalRun={action:'temporal-run';result:Record<string,unknown>;temporal:{schema:'waveflow-temporal-v1';ticks:Tick[]};warnings?:string[]};
type MetricStats={n:number;mean:number;sample_sd:number|null;standard_error:number|null};
type ExperimentRow={case_index:number;seed:number;factors:Scalar[];metrics:Record<string,number>;graph_sha256:string};
type ExperimentSummary={case_index:number;factors:Scalar[];metrics:Record<string,MetricStats>};
export type ExperimentRun={action:'experiment-run';result:Record<string,unknown>;experiment:{schema:'waveflow-experiment-v1';manifest:Record<string,unknown>;rows:ExperimentRow[];summaries:ExperimentSummary[];csv:string};warnings?:string[]};

const fieldNames=(n:Component|undefined)=>n?['x','y','z',...Object.keys(n.params).filter(k=>!k.includes('.')&&k.length<=121&&(typeof n.params[k]!=='string'||String(n.params[k]).length<=256)).map(k=>'params.'+k)]:[];
const nodeValue=(n:Component,field:string):Scalar=>field.startsWith('params.')?n.params[field.slice(7)]:n[field as 'x'|'y'|'z'];
const mobile=(p:Project)=>p.nodes.filter(n=>n.type==='ue'||n.type==='human'||n.type==='iq-rx');
const filename=(p:Project)=>p.name.replace(/[^a-zA-Z0-9_-]+/g,'-')||'waveflow';
const number=(s:string,label:string,min:number,max:number,integer=false)=>{
 const n=Number(s);
 if(!s.trim()||!Number.isFinite(n)||n<min||n>max||integer&&!Number.isInteger(n))throw Error(label+' must be '+(integer?'an integer':'a number')+' between '+min+' and '+max+'.');
 return n;
};
const display=(v:unknown):string=>typeof v==='number'&&Number.isFinite(v)?Number(v.toPrecision(7)).toString():v===null||v===undefined?'—':typeof v==='object'?JSON.stringify(v):String(v);
export const defaultTemporalDraft=():TemporalDraft=>({steps:'5',dt_s:'0.1',velocities:{}});
function defaultMetric(p:Project):MetricDraft{
 const ue=p.nodes.find(n=>n.type==='ue');
 if(ue)return {node_id:ue.id,name:'snr_dB',path:'summary.snr_dB'};
 const rx=p.nodes.find(n=>n.type==='iq-rx');
 if(rx)return {node_id:rx.id,name:'evm_rms',path:'summary.evm_rms'};
 const source=p.nodes.find(n=>n.type==='ap'||n.type==='rf-source');
 return source?{node_id:source.id,name:'source_power_dBm',path:'summary.source_power_dBm'}:{node_id:p.nodes[0]?.id??'',name:'metric',path:'summary.'};
}
function defaultFactor(p:Project):FactorDraft{
 const source=p.nodes.find(n=>(n.type==='ap'||n.type==='iq-tx')&&typeof n.params.powerDbm==='number');
 if(source){
  const power=Number(source.params.powerDbm);const levels=source.type==='iq-tx'?(power<=-90?[power,power+10]:[Math.max(-100,power-10),power]):[10,20];
  return {node_id:source.id,field:'params.powerDbm',values:JSON.stringify(levels)};
 }
 const n=p.nodes[0];
 return {node_id:n?.id??'',field:'x',values:JSON.stringify(n?[n.x]:[0])};
}
export const defaultExperimentDraft=(p:Project):ExperimentDraft=>({
 action:p.nodes.some(n=>n.type==='control-delay')?'temporal-run':'graph-run',
 seeds:[p.settings.seed,(p.settings.seed+1)%2**32].join(', '),
 factors:p.nodes.length?[defaultFactor(p)]:[],
 metrics:[defaultMetric(p)],
});

export function temporalConfig(draft:TemporalDraft,p:Project):TemporalConfig{
 const steps=number(draft.steps,'Ticks',1,64,true),dt_s=number(draft.dt_s,'Tick interval',.001,10);
 if(p.nodes.length*steps>512)throw Error('Total component executions exceed 512. Reduce ticks or components.');
 const velocities_m_s:Record<string,Velocity>={};
 for(const node of mobile(p)){
  const values=draft.velocities[node.id];
  if(values)velocities_m_s[node.id]=values.map((v,i)=>number(v,node.name+' V'+['x','y','z'][i],-100,100)) as Velocity;
 }
 return {steps,dt_s,velocities_m_s};
}
export function experimentConfig(draft:ExperimentDraft,p:Project,clock:TemporalDraft):ExperimentConfig{
 if(!p.nodes.length)throw Error('Add executable components to the project.');
 if(draft.action==='graph-run'&&p.nodes.some(n=>n.type==='control-delay'))throw Error('Control delay is temporal-only. Select Temporal graph execution.');
 const seeds=draft.seeds.split(',').map(s=>number(s,'Seed',0,2**32-1,true));
 if(new Set(seeds).size!==seeds.length)throw Error('Replicate seeds must be unique.');
 const factors=draft.factors.map(f=>{
  const node=p.nodes.find(n=>n.id===f.node_id);
  if(!node||!fieldNames(node).includes(f.field))throw Error('Select an existing factor component and field.');
  let values:unknown;
  try{values=JSON.parse(f.values)}catch{throw Error('Factor values must be a JSON array, e.g. [10,20] or ["value-a","value-b"].');}
  if(!Array.isArray(values)||!values.length||values.length>8||values.some(v=>!['number','boolean','string'].includes(typeof v)||typeof v==='number'&&!Number.isFinite(v)))throw Error('Each factor requires 1–8 finite scalar values.');
  if(values.some(v=>typeof v!==typeof nodeValue(node,f.field)||typeof v==='string'&&v.length>256))throw Error('Factor values must match the existing field type.');
  if(new Set(values.map(v=>JSON.stringify(v))).size!==values.length)throw Error('Factor values must be unique.');
  return {node_id:f.node_id,field:f.field,values:values as Scalar[]};
 });
 if(new Set(factors.map(f=>JSON.stringify([f.node_id,f.field]))).size!==factors.length)throw Error('Each factor must target a distinct component field.');
 if(factors.length>4)throw Error('Use at most four factors.');
 const metrics=draft.metrics.map(m=>{
  const name=m.name.trim(),tokens=m.path.split('.').map(s=>s.trim());
  if(!/^[A-Za-z][A-Za-z0-9_-]{0,63}$/.test(name)||!p.nodes.some(n=>n.id===m.node_id)||tokens.some(s=>!s||s.length>128)||!['summary','outputs'].includes(tokens[0])||tokens.length<2||tokens.length>16)throw Error('Each metric needs a valid name, component and 2–16 path tokens starting with summary or outputs.');
  const path=tokens.map(s=>/^\d+$/.test(s)?number(s,'Metric array index',0,1_000_000,true):s);
  return {name,node_id:m.node_id,path};
 });
 if(!metrics.length||new Set(metrics.map(m=>m.name)).size!==metrics.length)throw Error('Define at least one metric with a unique name.');
 const cases=factors.reduce((count,f)=>count*f.values.length,1),runs=cases*seeds.length,steps=draft.action==='temporal-run'?temporalConfig(clock,p).steps:1;
 if(runs>32)throw Error('Experiment exceeds 32 runs. Reduce factor levels or seeds.');
 if(runs*p.nodes.length*steps>192)throw Error('Experiment exceeds 192 component executions. Reduce runs, ticks or components.');
 return {action:draft.action,seeds,factors,metrics};
}
function check(fn:()=>unknown){try{fn();return ''}catch(e){return (e as Error).message}}
function Metrics({items}:{items:[string,unknown][]}) {
 const isHash=([label]:[string,unknown])=>/sha256$/i.test(label);
 return <><div className="research-metrics">{items.filter(item=>!isHash(item)).map(([label,value])=><div key={label}><span>{label}</span><b>{display(value)}</b></div>)}</div>
 {items.filter(isHash).map(([label,value])=><div className="study-fingerprint" key={label}><span>{label}</span><code>{display(value)}</code></div>)}</>;
}
function Warnings({warnings}:{warnings?:string[]}){return warnings?.length?<section className="research-section graph-warnings"><h3>Execution notes</h3><ul>{warnings.map((warning,i)=><li key={i}>{warning}</li>)}</ul></section>:null}

export function TemporalWorkspace({project,draft,onChange,busy,run,onRun}:{project:Project;draft:TemporalDraft;onChange:(v:TemporalDraft)=>void;busy:boolean;run:TemporalRun|null;onRun:()=>void}){
 const [tickIndex,setTickIndex]=useState(0);
 const [metricKey,setMetricKey]=useState('');
 const err=check(()=>temporalConfig(draft,project));
 const ticks=run?.temporal.ticks??[];
 const tick=ticks[Math.min(tickIndex,ticks.length-1)];
 const choices=(ticks[0]?.graph.nodes??[]).flatMap(n=>Object.entries(n.summary).filter(([,v])=>typeof v==='number'&&Number.isFinite(v)).map(([field])=>({key:JSON.stringify([n.id,field]),id:n.id,field,label:n.name+' · '+field})));
 const choice=choices.find(m=>m.key===metricKey)??choices.find(m=>m.field==='snr_dB')??choices[0];
 const points=choice?ticks.flatMap(t=>{const v=t.graph.nodes.find(n=>n.id===choice.id)?.summary[choice.field];return typeof v==='number'&&Number.isFinite(v)?[{x:t.time_s,y:v}]:[]}):[];
 return <div className="research-view study-view">
  <div className="research-heading"><div className="research-icon"><Clock3 size={22}/></div><div><div className="reference-kicker">STATEFUL SIMULATION</div><h2>Temporal execution</h2><p>Run the same typed graph at explicit time steps. A Control delay emits the previous tick's beam command; every other dependency executes within the current tick.</p></div></div>
  <section className="research-section">
   <div className="research-section-title"><h3>Clock &amp; motion</h3><span>Seconds · metres / second</span></div>
   <fieldset disabled={busy} className="study-fields">
    <div className="study-field-grid"><label>Ticks (1–64)<input aria-label="Ticks" type="number" min="1" max="64" step="1" value={draft.steps} onChange={e=>onChange({...draft,steps:e.target.value})}/></label><label>Tick interval (s)<input aria-label="Tick interval (s)" type="number" min=".001" max="10" step="any" value={draft.dt_s} onChange={e=>onChange({...draft,dt_s:e.target.value})}/></label></div>
    {mobile(project).length>0&&<><h4>Linear target motion</h4><p>Specify a constant world-frame velocity, or leave a target stationary. The project geometry itself is not changed.</p>{project.nodes.some(n=>n.type==='iq-rx')&&<p>Baseband paths recompute from each tick’s geometry; this does not model temporally correlated fading.</p>}<div className="graph-table-wrap"><table className="study-motion"><thead><tr><th>Component</th><th>Vx (m/s)</th><th>Vy (m/s)</th><th>Vz (m/s)</th></tr></thead><tbody>{mobile(project).map(n=><tr key={n.id}><th scope="row">{n.name}</th>{(['x','y','z'] as const).map((axis,i)=><td key={axis}><input aria-label={n.name+' V'+axis+' (m/s)'} type="number" min="-100" max="100" step="any" value={draft.velocities[n.id]?.[i]??'0'} onChange={e=>{const v:[string,string,string]=[...(draft.velocities[n.id]??['0','0','0'])];v[i]=e.target.value;onChange({...draft,velocities:{...draft.velocities,[n.id]:v}})}}/></td>)}</tr>)}</tbody></table></div><button className="research-button" onClick={()=>onChange({...draft,velocities:{}})}>Reset motion</button></>}
    <p>Seed advances from the project seed once per tick. Component-specific seeds remain explicit. Delay memory is initialized at the beginning of each run and updated after all current-tick outputs.</p>
   </fieldset>
   {project.nodes.some(n=>n.type==='control-delay')&&<p className="study-info"><b>{project.nodes.filter(n=>n.type==='control-delay').length} delay block(s)</b> · Set Initial azimuth in component Properties. Only delayed control edges may break instantaneous cycles.</p>}
   {err&&<p className="study-error" role="alert">{err}</p>}
   <div className="study-actions"><button className="research-button reference-primary" disabled={busy||!project.nodes.length||!!err} onClick={()=>{setTickIndex(0);onRun()}}>{busy?'Executing…':'Run temporal graph'}</button><span>{project.nodes.length} components · up to 512 executions, 16 heavy executions · 24 MB evidence cap</span></div>
  </section>
  {run?<><section className="research-section">
    <div className="research-section-title"><h3>Temporal result</h3><button className="research-button" onClick={()=>saveFile(filename(project)+'-temporal-evidence.json',JSON.stringify({project,temporal_config:temporalConfig(draft,project),run},null,2))}><Download size={14}/> Export temporal evidence</button></div>
    <Metrics items={Object.entries(run.result).map(([k,v])=>[k.replaceAll('_',' '),v])}/>
   </section><section className="research-section">
    <div className="research-section-title"><h3>Timeline</h3><span>{ticks.length} ticks</span></div>
    {choice&&<label className="study-select">Metric over time<select aria-label="Timeline metric" value={choice.key} onChange={e=>setMetricKey(e.target.value)}>{choices.map(m=><option key={m.key} value={m.key}>{m.label}</option>)}</select></label>}
    {choice&&points.length>0&&<Plot title={choice.label} data={points} xLabel="Time (s)" yLabel={choice.field} scatter={points.length===1}/>}
    {tick&&<><label className="study-select">Tick evidence<select aria-label="Timeline tick" value={ticks.indexOf(tick)} onChange={e=>setTickIndex(Number(e.target.value))}>{ticks.map((t,i)=><option key={t.tick} value={i}>Tick {t.tick} · {display(t.time_s)} s</option>)}</select></label>
    <Metrics items={[['Tick',tick.tick],['Time (s)',tick.time_s],['Seed',tick.seed]]}/>
    {!!Object.keys(tick.positions_m??{}).length&&<div className="graph-table-wrap study-position"><table><thead><tr><th>Target</th><th>X (m)</th><th>Y (m)</th><th>Z (m)</th></tr></thead><tbody>{Object.entries(tick.positions_m).map(([id,v])=><tr key={id}><td>{project.nodes.find(n=>n.id===id)?.name??id}</td>{v.map((x,i)=><td key={i}>{display(x)}</td>)}</tr>)}</tbody></table></div>}</>}
   </section>
   {tick&&<GraphTrace key={tick.tick} graph={tick.graph} project={project}/>}
   <Warnings warnings={run.warnings}/>
  </>:<section className="research-section evidence-notes"><h3>No current temporal evidence</h3><p>A fresh run starts with the configured state and predictable seed schedule. Project or clock edits invalidate previous results. This is a bounded discrete simulation, not live hardware control, a continuous-time scheduler or a general stateful RF channel model.</p></section>}
 </div>;
}

export function ExperimentWorkspace({project,clock,draft,onChange,busy,run,onRun}:{project:Project;clock:TemporalDraft;draft:ExperimentDraft;onChange:(v:ExperimentDraft)=>void;busy:boolean;run:ExperimentRun|null;onRun:()=>void}){
 const err=check(()=>experimentConfig(draft,project,clock));
 const updateFactor=(i:number,f:FactorDraft)=>onChange({...draft,factors:draft.factors.map((v,j)=>j===i?f:v)});
 const updateMetric=(i:number,m:MetricDraft)=>onChange({...draft,metrics:draft.metrics.map((v,j)=>j===i?m:v)});
 const config=err?null:experimentConfig(draft,project,clock);
 const cases=config?.factors.reduce((count,f)=>count*f.values.length,1);
 const result=run?.experiment;
 return <div className="research-view study-view">
  <div className="research-heading"><div className="research-icon"><FlaskConical size={22}/></div><div><div className="reference-kicker">REPRODUCIBLE RESEARCH</div><h2>Scientific experiments</h2><p>Repeat the current graph across explicit factor levels and paired seeds. Capture numerical metrics by inspecting the graph's actual emitted artifacts, not fitted or invented measurements.</p></div></div>
  <section className="research-section">
   <div className="research-section-title"><h3>Experiment design</h3><button className="research-button" disabled={busy} onClick={()=>onChange(defaultExperimentDraft(project))}>Reset design</button></div>
   <fieldset className="study-fields" disabled={busy}>
    <div className="study-field-grid"><label>Execution mode<select aria-label="Experiment execution mode" value={draft.action} onChange={e=>onChange({...draft,action:e.target.value as ExperimentDraft['action']})}><option value="graph-run">Static graph</option><option value="temporal-run">Temporal graph</option></select></label><label>Seeds (comma-separated)<input aria-label="Replicate seeds" value={draft.seeds} onChange={e=>onChange({...draft,seeds:e.target.value})}/></label></div>
    <p>{draft.action==='temporal-run'?'Uses the current Temporal clock and velocities; each metric is taken at the final tick of each fresh run.':'Uses a fresh graph snapshot for each run. The same seeds are repeated for each factor combination.'}</p>
    <h4>Factors</h4><p>Change existing scalar fields only. Values are JSON arrays, such as [10,20,30]. Factor combinations form a Cartesian product.</p>
    <div className="study-design-list">{draft.factors.map((f,i)=>{const node=project.nodes.find(n=>n.id===f.node_id);return <div key={i} className="study-design-row study-factor">
      <label>Component<select aria-label={'Factor '+(i+1)+' component'} value={f.node_id} onChange={e=>{const n=project.nodes.find(v=>v.id===e.target.value)!;updateFactor(i,{node_id:n.id,field:'x',values:JSON.stringify([n.x])})}}>{!node&&<option value={f.node_id}>Select a component</option>}{project.nodes.map(n=><option key={n.id} value={n.id}>{n.name}</option>)}</select></label>
      <label>Field<select aria-label={'Factor '+(i+1)+' field'} value={f.field} onChange={e=>updateFactor(i,{...f,field:e.target.value,values:JSON.stringify([nodeValue(node!,e.target.value)])})}>{!fieldNames(node).includes(f.field)&&<option value={f.field}>Select a field</option>}{fieldNames(node).map(field=><option key={field}>{field}</option>)}</select></label>
      <label>Values<input aria-label={'Factor '+(i+1)+' values'} value={f.values} onChange={e=>updateFactor(i,{...f,values:e.target.value})}/></label><button className="research-button study-remove" aria-label={'Remove factor '+(i+1)} onClick={()=>onChange({...draft,factors:draft.factors.filter((_,j)=>i!==j)})}><Trash2 size={14}/></button>
    </div>})}</div>
    <button className="research-button" disabled={draft.factors.length>=4||!project.nodes.length} onClick={()=>onChange({...draft,factors:[...draft.factors,defaultFactor(project)]})}><Plus size={13}/> Add factor</button>
    <h4>Numeric metrics</h4><p>Enter a dot-separated field path inside a graph node record; e.g. summary.snr_dB or outputs.rf-out.value.source_power_dBm. Use Graph results to identify valid fields. Missing or nonnumeric metrics are errors.</p>
    <div className="study-design-list">{draft.metrics.map((m,i)=><div key={i} className="study-design-row study-metric"><label>Name<input aria-label={'Metric '+(i+1)+' name'} value={m.name} onChange={e=>updateMetric(i,{...m,name:e.target.value})}/></label><label>Component<select aria-label={'Metric '+(i+1)+' component'} value={m.node_id} onChange={e=>updateMetric(i,{...m,node_id:e.target.value})}>{!project.nodes.some(n=>n.id===m.node_id)&&<option value={m.node_id}>Select a component</option>}{project.nodes.map(n=><option key={n.id} value={n.id}>{n.name}</option>)}</select></label><label>Metric path<input aria-label={'Metric '+(i+1)+' path'} value={m.path} onChange={e=>updateMetric(i,{...m,path:e.target.value})}/></label><button className="research-button study-remove" aria-label={'Remove metric '+(i+1)} disabled={draft.metrics.length===1} onClick={()=>onChange({...draft,metrics:draft.metrics.filter((_,j)=>i!==j)})}><Trash2 size={14}/></button></div>)}</div>
    <button className="research-button" disabled={draft.metrics.length>=8||!project.nodes.length} onClick={()=>onChange({...draft,metrics:[...draft.metrics,{...defaultMetric(project),name:'metric_'+(draft.metrics.length+1)}]})}><Plus size={13}/> Add metric</button>
   </fieldset>
   {err&&<p className="study-error" role="alert">{err}</p>}
   {config&&<Metrics items={[['Cases',cases],['Replicates / case',config.seeds.length],['Total runs',cases!*config.seeds.length],['Metrics',config.metrics.length]]}/>}
   <div className="study-actions"><button className="research-button reference-primary" disabled={busy||!!err} onClick={onRun}>{busy?'Executing…':'Run experiment'}</button><span>Up to 32 runs · 192 component executions · 8 heavy executions</span></div>
  </section>
  {result&&run?<><section className="research-section">
   <div className="research-section-title"><h3>Experiment evidence</h3><span>Backend result</span></div>
   <Metrics items={Object.entries(run.result).map(([k,v])=>[k.replaceAll('_',' '),v])}/>
   <div className="study-actions"><button className="research-button reference-primary" onClick={()=>saveFile(filename(project)+'-experiment-evidence.json',JSON.stringify(run,null,2))}><Download size={14}/> Export experiment JSON</button><button className="research-button" onClick={()=>saveFile(filename(project)+'-experiment.csv',result.csv,'text/csv;charset=utf-8')}><Download size={14}/> Export experiment CSV</button></div>
  </section>
  <section className="research-section"><h3>Case summaries</h3><p>Sample standard deviation (SD) and standard error (SE) describe variation across the specified seeds. They are not calibrated hardware uncertainty or independent measurements. One seed cannot estimate spread.</p>
   <div className="graph-table-wrap"><table className="study-results"><thead><tr><th>Case</th><th>Factor levels</th><th>Metric</th><th>n</th><th>Mean</th><th>Sample SD</th><th>SE</th></tr></thead><tbody>{result.summaries.flatMap(row=>Object.entries(row.metrics).map(([name,m])=><tr key={row.case_index+':'+name}><td>{row.case_index}</td><td>{display(row.factors)}</td><td>{name}</td><td>{m.n}</td><td>{display(m.mean)}</td><td>{display(m.sample_sd)}</td><td>{display(m.standard_error)}</td></tr>))}</tbody></table></div>
  </section>
  <section className="research-section"><h3>Run-level metrics</h3><div className="graph-table-wrap"><table className="study-results"><thead><tr><th>Case</th><th>Seed</th><th>Factor levels</th>{Object.keys(result.rows[0]?.metrics??{}).map(k=><th key={k}>{k}</th>)}</tr></thead><tbody>{result.rows.map(row=><tr key={row.case_index+':'+row.seed}><td>{row.case_index}</td><td>{row.seed}</td><td>{display(row.factors)}</td>{Object.keys(result.rows[0]?.metrics??{}).map(k=><td key={k}>{display(row.metrics[k])}</td>)}</tr>)}</tbody></table></div><p>Export JSON for the replayable manifest, seed-level results, provenance and fingerprints; CSV preserves backend numeric values for analysis.</p></section>
  <Warnings warnings={run.warnings}/>
  </>:<section className="research-section evidence-notes"><h3>No current experiment evidence</h3><p>Run the design to obtain actual seed-level metrics and descriptive statistics. Project or design edits invalidate previous results. No inferred validation or measured-data claim.</p></section>}
 </div>;
}
