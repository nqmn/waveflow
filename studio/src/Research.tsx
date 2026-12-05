import React,{useEffect,useMemo,useState} from 'react';
import {BookOpen,CheckCircle2,ChevronRight,ChevronLeft,CircleAlert,ClipboardCheck,Database,Download,ExternalLink,FlaskConical,FolderOpen,LockKeyhole,Play,Search,X} from 'lucide-react';
import {isMLAction,isMLDataset,datasetSourceLabel,datasetProvenance,exportDatasetCSV,suggestedDatasetConfig,type MLDataset,type Project} from './model';
import {PhaseGrid} from './Charts';

export type Evidence=Record<string,any>;
export interface ReferenceSummary {
  id:string;title:string;description:string;kind:string;action:string;source?:string|string[];source_url?:string;limitations?:string|string[];dataset_required?:boolean;dataset_schema?:string;dataset_instructions?:string;dataset_url?:string;
}
export interface ReferenceCheck {
  id:string;description:string;expected:unknown;tolerance?:unknown;unit?:string;formula?:string;actual?:unknown;passed?:boolean;[key:string]:unknown;
}
export interface ReferenceTemplate extends ReferenceSummary {project:Project;checks:ReferenceCheck[];[key:string]:unknown}
export interface ValidationReport {
  template_id:string;modified:boolean;passed:boolean;status?:'pass'|'fail'|'data_required'|'fixture_only';checks:ReferenceCheck[];run:Evidence;warnings?:string[];[key:string]:unknown;
}
export const RESEARCH_ACTIONS=['single-beam','multi-select','cooperative','lidar','tracking','ml-beam','phase-compare','paper','simris-reference','liu2024','vordonis2025','nazar-channel','nazar-gnn','deepsense','zakeri-kd','sigma-isac','jrdb-human','ml-train','ml-predict','ml-beam-evaluate'];
export function actionLabel(a:string){return ({'single-beam':'Single-RIS beamforming','multi-select':'Multi-RIS selection','cooperative':'Cooperative phase alignment','lidar':'LiDAR localization','tracking':'Adaptive human tracking','ml-beam':'ML-assisted beamforming','phase-compare':'Phase quantization comparison','paper':'Published research validation','simris-reference':'SimRIS published-model validation','liu2024':'Liu et al. reference','vordonis2025':'Vordonis et al. reference','nazar-channel':'Nazar LiDAR–RIS channel','nazar-gnn':'Nazar multi-user GNN','deepsense':'DeepSense measured beams','zakeri-kd':'Lightweight knowledge distillation','sigma-isac':'SiGMA-inspired ISAC','jrdb-human':'JRDB human detection','ml-train':'ML Predictor · training & holdout','ml-predict':'ML Predictor · frozen inference','ml-beam-evaluate':'ML Predictor · native RF evaluation','connect':'RIS connect','direct':'Direct link','cascade':'RF cascade','sweep':'Beam sweep'} as Record<string,string>)[a]??a}
const strList=(v:unknown):string[]=>Array.isArray(v)?v.filter(x=>typeof x==='string'):typeof v==='string'?[v]:[];
export async function getReferenceTemplate(id:string):Promise<ReferenceTemplate>{
 const r=await fetch('/studio/api/templates/'+encodeURIComponent(id));
 const body=await r.json();
 if(!r.ok||body.error||!body.template)throw Error(body.error||'Reference template unavailable');
 return body.template;
}
export function saveFile(filename:string,content:string,type='application/json'){
 const blob=new Blob([content],{type}),url=URL.createObjectURL(blob),link=document.createElement('a');link.href=url;link.download=filename;link.click();window.setTimeout(()=>URL.revokeObjectURL(url),1000);
}
function val(v:unknown){
 if(v===null||v===undefined)return '—';
 if(typeof v==='number')return Number.isFinite(v)?String(Number(v.toPrecision(8))):'—';
 if(typeof v==='boolean')return v?'Yes':'No';
 return typeof v==='object'?JSON.stringify(v):String(v);
}
function sources(value:unknown){
 return strList(value).map((source,i)=><p key={i}>{/^https?:\/\//i.test(source)?<a href={source} target="_blank" rel="noreferrer"><ExternalLink size={12}/> {source}</a>:source}</p>);
}
function checkPass(c:ReferenceCheck){return c.passed===true}
export function validationLabel(report:ValidationReport|null){return report?(report.status==='data_required'?'DATA REQUIRED':report.status==='fixture_only'?'FIXTURE ONLY':report.passed?'PASS':'FAIL'):'NOT VALIDATED'}
export function validationClass(report:ValidationReport|null){return report&&!['data_required','fixture_only'].includes(report.status??'')?(report.passed?'pass':'fail'):'pending'}
function displayedSources(t:ReferenceTemplate|null|undefined){return Array.from(new Set([...strList(t?.source),...strList(t?.source_url)]))}
function CheckTable({checks,observed=false}:{checks:ReferenceCheck[];observed?:boolean}){
 if(!checks?.length)return <div className="empty-state">No reference checks provided.</div>;
 return <div className="evidence-table check-table"><table><thead><tr><th>Validation criterion</th><th>Expected</th>{observed&&<th>Observed</th>}<th>Tolerance</th>{observed&&<th>Result</th>}</tr></thead><tbody>{checks.map((c,i)=><tr key={c.id??i}><td><b>{c.description??c.id}</b>{c.formula&&<small className="reference-formula">{c.formula}</small>}</td><td>{c.operator==='min'?'≥ ':c.operator==='max'?'≤ ':''}{val(c.expected)} {c.unit??''}</td>{observed&&<td>{val(c.actual)} {c.unit??''}</td>}<td>{val(c.tolerance)} {c.unit??''}</td>{observed&&<td><span className={'reference-badge '+(c.status==='not_run'?'pending':checkPass(c)?'pass':'fail')}>{c.status==='not_run'?'NOT RUN':checkPass(c)?'PASS':'FAIL'}</span></td>}</tr>)}</tbody></table></div>
}
export function TemplateLibrary({onClose,onLoad,activeId}:{onClose:()=>void;onLoad:(t:ReferenceTemplate)=>void;activeId?:string}){
 const [list,setList]=useState<ReferenceSummary[]>([]),[loading,setLoading]=useState(true),[error,setError]=useState(''),[query,setQuery]=useState(''),[selected,setSelected]=useState(activeId??''),[detail,setDetail]=useState<ReferenceTemplate|null>(null),[detailLoading,setDetailLoading]=useState(false),[detailError,setDetailError]=useState('');
 useEffect(()=>{let alive=true;fetch('/studio/api/templates').then(async r=>{let d=await r.json();if(!r.ok||d.error||!Array.isArray(d.templates))throw Error(d.error||'Unable to retrieve reference templates');return d.templates as ReferenceSummary[]}).then(templates=>{if(alive){setList(templates);setSelected(id=>templates.some(t=>t.id===id)?id:templates[0]?.id??'')}}).catch(e=>alive&&setError(String(e.message??e))).finally(()=>alive&&setLoading(false));return()=>{alive=false}},[]);
 useEffect(()=>{if(!selected)return;let alive=true;setDetail(null);setDetailError('');setDetailLoading(true);getReferenceTemplate(selected).then(t=>alive&&setDetail(t)).catch(e=>alive&&setDetailError(String(e.message??e))).finally(()=>alive&&setDetailLoading(false));return()=>{alive=false}},[selected]);
 useEffect(()=>{const event=(e:KeyboardEvent)=>{if(e.key==='Escape'){e.stopPropagation();onClose()}};window.addEventListener('keydown',event);return()=>window.removeEventListener('keydown',event)},[onClose]);
 const visible=list.filter(t=>[t.title,t.description,t.kind,t.action].join(' ').toLowerCase().includes(query.toLowerCase()));
 return <div className="reference-backdrop" onMouseDown={e=>{if(e.target===e.currentTarget)onClose()}}>
   <section className="reference-dialog" role="dialog" aria-modal="true" aria-label="Reference templates">
    <header className="reference-dialog-header"><div className="research-icon"><BookOpen size={21}/></div><div><h2>Reference templates</h2><p>Reproducible beamforming and sensing experiments</p></div><button aria-label="Close template library" title="Close template library" onClick={onClose}><X size={20}/></button></header>
    <div className="reference-dialog-body">
      <aside className="reference-list"><div className="reference-search"><Search size={15}/><input aria-label="Search reference templates" placeholder="Search experiments…" value={query} onChange={e=>setQuery(e.target.value)} autoFocus/></div><div className="reference-list-label">{visible.length} REFERENCE EXPERIMENT{visible.length===1?'':'S'}</div>
      {loading?<p className="reference-placeholder">Loading templates…</p>:error?<p className="reference-placeholder reference-error">{error}</p>:!visible.length?<p className="reference-placeholder">No templates match your search.</p>:visible.map(t=><button className={'reference-option '+(t.id===selected?'active':'')} key={t.id} onClick={()=>setSelected(t.id)}><span><small>{t.kind}</small><b>{t.title}</b><span>{actionLabel(t.action)}</span></span><ChevronRight size={14}/></button>)}</aside>
      <main className="reference-detail">
       {detailLoading?<div className="empty-state">Loading reference configuration…</div>:detailError?<div className="reference-error">{detailError}</div>:detail?<><div className="reference-kicker"><LockKeyhole size={12}/> VERSIONED REFERENCE · READ-ONLY {typeof detail.template_version==='string'||typeof detail.template_version==='number'?'· v'+String(detail.template_version):''}</div><h2>{detail.title}</h2><p className="reference-description">{detail.description}</p><div className="reference-facts"><div><span>Analysis</span><b>{actionLabel(detail.action)}</b></div><div><span>Components</span><b>{detail.project?.nodes?.length??'—'}</b></div><div><span>Random seed</span><b>{detail.project?.settings?.seed??'—'}</b></div><div><span>Checks</span><b>{detail.checks?.length??0}</b></div></div>
       {detail.dataset_schema&&<div className="dataset-note"><b>{detail.dataset_required?'External dataset required':'Optional external dataset'} · {detail.dataset_schema}</b><p>{detail.dataset_instructions}</p>{detail.dataset_url&&<a href={detail.dataset_url} target="_blank" rel="noreferrer">Dataset source <ExternalLink size={12}/></a>}</div>}
       <h3>Expected results</h3><p className="reference-hint">These values come from the packaged reference. No test has been run yet.</p><CheckTable checks={detail.checks}/>
       {displayedSources(detail).length>0&&<><h3>Source</h3><div className="reference-sources">{sources(displayedSources(detail))}</div></>}
       {strList(detail.limitations).length>0&&<><h3>Assumptions &amp; limitations</h3><ul className="reference-limitations">{strList(detail.limitations).map((v,i)=><li key={i}>{v}</li>)}</ul></>}
       </>:<div className="empty-state">Choose an experiment to inspect its reference values.</div>}
      </main>
    </div>
    <footer className="reference-dialog-footer"><span><LockKeyhole size={14}/> An editable copy is created; original references remain unchanged.</span><button onClick={onClose}>Cancel</button><button className="reference-primary" disabled={!detail||detailLoading} onClick={()=>detail&&onLoad(detail)}><BookOpen size={15}/> Load template</button></footer>
   </section>
 </div>
}
function rowsAsObjects(rows:unknown):Evidence[]{
 if(!Array.isArray(rows))return [];
 return rows.map((r,i)=>Array.isArray(r)?Object.fromEntries(r.map((v,j)=>['column_'+(j+1),v])):r&&typeof r==='object'?r:{index:i,value:r});
}
function exportCSV(filename:string,rows:unknown){
 const values=rowsAsObjects(rows);if(!values.length)return;
 const keys=Array.from(new Set(values.flatMap(Object.keys)));
 // Protect CSV consumers from interpreting textual fields as spreadsheet formulas.
 const cell=(v:unknown)=>{let s=v===null||v===undefined?'':typeof v==='object'?JSON.stringify(v):String(v);if(typeof v==='string'&&/^[=+\-@\t\r]/.test(s))s="'"+s;return '"'+s.replaceAll('"','""')+'"'};
 saveFile(filename,[keys.map(cell).join(','),...values.map(r=>keys.map(k=>cell(r[k])).join(','))].join('\n'),'text/csv;charset=utf-8');
}
function EvidenceRows({rows,title='Detailed results'}:{rows:unknown;title?:string}){
 const data=rowsAsObjects(rows);if(!data.length)return null;
 const keys=Array.from(new Set(data.flatMap(Object.keys)));
 return <section className="research-section"><div className="research-section-title"><h3>{title}</h3><span>{data.length} rows</span></div><div className="evidence-table"><table><thead><tr>{keys.map(k=><th key={k}>{k.replaceAll('_',' ')}</th>)}</tr></thead><tbody>{data.slice(0,300).map((r,i)=><tr key={i}>{keys.map(k=><td key={k}>{typeof r[k]==='boolean'&&['pass','passed'].includes(k)?<span className={'reference-badge '+(r[k]?'pass':'fail')}>{r[k]?'PASS':'FAIL'}</span>:val(r[k])}</td>)}</tr>)}</tbody></table></div>{data.length>300&&<p className="reference-hint">Showing 300 rows. Export CSV or JSON to inspect every row.</p>}</section>
}
type Series={label:string;color:string;points:{x:number;y:number}[]};
const palette=['#1697a6','#cf913a','#8c75c8','#5487cc','#258a69','#d26b81'];
function finite(n:unknown):n is number{return typeof n==='number'&&Number.isFinite(n)}
function EvidencePlot({title,xLabel,yLabel,series,scatter=false,sameScale=false}:{title:string;xLabel:string;yLabel:string;series:Series[];scatter?:boolean;sameScale?:boolean}){
 const all=series.flatMap(s=>s.points).filter(p=>finite(p.x)&&finite(p.y));if(!all.length)return null;
 const width=580,height=240,pad={left:61,right:17,top:15,bottom:43};const pw=width-pad.left-pad.right,ph=height-pad.top-pad.bottom;
 let minX=Math.min(...all.map(p=>p.x)),maxX=Math.max(...all.map(p=>p.x)),minY=Math.min(...all.map(p=>p.y)),maxY=Math.max(...all.map(p=>p.y));
 if(minX===maxX){minX-=1;maxX+=1}if(minY===maxY){minY-=1;maxY+=1}
 if(sameScale){const scale=Math.max((maxX-minX)/pw,(maxY-minY)/ph);const cx=(minX+maxX)/2,cy=(minY+maxY)/2;minX=cx-pw*scale/2;maxX=cx+pw*scale/2;minY=cy-ph*scale/2;maxY=cy+ph*scale/2}
 const fx=(x:number)=>pad.left+pw*(x-minX)/(maxX-minX),fy=(y:number)=>pad.top+ph*(maxY-y)/(maxY-minY);
 return <section className="research-plot"><h3>{title}</h3><svg role="img" aria-label={title} viewBox={`0 0 ${width} ${height}`}>
 {Array.from({length:5},(_,i)=>{const t=i/4,xx=pad.left+t*pw,yy=pad.top+t*ph;return <g key={i}><line x1={xx} x2={xx} y1={pad.top} y2={pad.top+ph} className="plot-grid"/><line y1={yy} y2={yy} x1={pad.left} x2={pad.left+pw} className="plot-grid"/><text x={xx} y={pad.top+ph+16} className="plot-tick" textAnchor="middle">{val(Number((minX+t*(maxX-minX)).toPrecision(4)))}</text><text x={pad.left-6} y={yy+3} className="plot-tick" textAnchor="end">{val(Number((maxY-t*(maxY-minY)).toPrecision(4)))}</text></g>})}
 {series.map((s,i)=>{const p=s.points.filter(v=>finite(v.x)&&finite(v.y));return scatter?<g key={i}>{p.map((v,j)=><circle key={j} cx={fx(v.x)} cy={fy(v.y)} r="1.7" fill={s.color} opacity=".63"/>)}</g>:<path key={i} d={p.map((v,j)=>`${j?'L':'M'}${fx(v.x)},${fy(v.y)}`).join(' ')} fill="none" stroke={s.color} strokeWidth="1.8"/>})}
 <text x={pad.left+pw/2} y={height-5} textAnchor="middle" className="plot-tick">{xLabel}</text><text transform={`translate(13 ${pad.top+ph/2}) rotate(-90)`} textAnchor="middle" className="plot-tick">{yLabel}</text></svg>
 <div className="research-legend">{series.filter(s=>s.points.length).map((s,i)=><span key={i}><i style={{background:s.color}}/>{s.label}</span>)}</div></section>
}
function EvidencePlots({run}:{run:Evidence}){
 const trace=rowsAsObjects(run.trace),cloud=rowsAsObjects(run.point_cloud),action=run.action;
 const plots:React.ReactNode[]=[];
 if(cloud.length){const grouped=new Map<string,{x:number;y:number}[]>();for(const p of cloud){const x=p.x??p.column_1,y=p.y??p.column_2;if(!finite(x)||!finite(y))continue;const label=p.label??'Point';if(!grouped.has(label))grouped.set(label,[]);grouped.get(label)!.push({x,y})}
 // The raw points remain downloadable; bounded display sampling protects the UI.
 const series=Array.from(grouped).map(([label,points],i)=>({label:String(label),color:label==='detected'?palette[0]:label==='background'?'#889aab':palette[i%palette.length],points:points.filter((_,i)=>i%Math.max(1,Math.ceil(points.length/2500))===0)}));
 plots.push(<EvidencePlot key="cloud" title="Observed point cloud · XY projection" xLabel="X (m)" yLabel="Y (m)" series={series} scatter sameScale/>);}
 if(trace.length){const xField=action==='zakeri-kd'?'horizon':action==='tracking'?'time_s':action==='ml-beam'?'case':['single-beam','liu2024'].includes(action)?'angle_deg':action==='phase-compare'?'bits':'x';
 const make=(key:string,label:string,i:number):Series=>({label,color:palette[i%palette.length],points:trace.map((r,j)=>({x:r[xField]??r.x??r.frame??j,y:r[key]})).filter(p=>finite(p.x)&&finite(p.y))});
 const snr=action==='tracking'?[make('estimated_snr_dB','Adaptive',0),make('static_snr_dB','Static',1),make('ideal_snr_dB','Ideal',2)]:action==='ml-beam'?[make('ml_snr_dB','Learned',0),make('geometry_snr_dB','Geometric',1),make('oracle_snr_dB','Oracle',2)]:[];
 if(snr.some(s=>s.points.length))plots.push(<EvidencePlot key="snr" title="Beamforming comparison" xLabel={action==='tracking'?'Time (s)':'Held-out case'} yLabel="SNR (dB)" series={snr}/>);
 else if(action==='single-beam'&&trace.some(r=>finite(r.ideal_dB)||finite(r.quantized_dB))){const series=[make('ideal_dB','Ideal phase',0),make('quantized_dB','Quantized phase',1)];plots.push(<EvidencePlot key="pattern" title="Normalized planar array response" xLabel="Azimuth (°)" yLabel="Normalized response (dB)" series={series}/>);}
 else if(action==='phase-compare'&&trace.some(r=>finite(r.quant_loss_dB))){plots.push(<EvidencePlot key="phaseLoss" title="Quantization loss by phase resolution" xLabel="Phase bits" yLabel="Loss (dB)" series={[make('quant_loss_dB','Quantization loss',0)]}/>);plots.push(<EvidencePlot key="phaseSNR" title="SNR by phase resolution" xLabel="Phase bits" yLabel="SNR (dB)" series={[make('snr_dB','SNR',1)]}/>);}
 else if(action==='liu2024'&&trace.some(r=>finite(r.power_db))){plots.push(<EvidencePlot key="liu" title="Far-field array response · ideal model" xLabel="Angle (°)" yLabel="Power (dB)" series={[make('power_db','Traditional',0),make('random_power_db','Random-map codeword',1),make('mf_power_db','Majority-fused codeword',2)]}/>);}
 else if(action==='vordonis2025'&&trace.some(r=>finite(r.y))){plots.push(<EvidencePlot key="vordonis" title="Normalized array factor · ideal model" xLabel="Angle (°)" yLabel="Normalized response (dB)" series={[make('y','Column-row scan',0),make('continuous_y','Continuous focusing',1),make('nearest_binary_y','Nearest binary',2)]}/>);}
 else if(action==='nazar-channel'){plots.push(<EvidencePlot key="nazar" title="Fixed-channel downlink power sweep" xLabel="Downlink power (dBm)" yLabel="Sum rate (bit/s/Hz)" series={[make('y','Illustrative MRT sum rate',0)]}/>);}
 else if(action==='jrdb-human'){plots.push(<EvidencePlot key="jrdb" title="Held-out receiver direction error" xLabel="Held-out frame" yLabel="Angle error (°)" series={[make('y','Estimated vs annotated center',0)]}/>);}
 else if(action==='nazar-gnn'){plots.push(<EvidencePlot key="gnn" title="GNN training ablation" xLabel="Epoch" yLabel="Sum rate (bit/s/Hz)" series={[make('y','With location',0),make('pilot_only','Pilot only',1)]}/>);}
 else if(action==='zakeri-kd'){plots.push(<EvidencePlot key="kd" title="Held-out Top-5 vs prediction horizon" xLabel="Future slot (0 = current)" yLabel="Top-5 accuracy (%)" series={[make('teacher_top5_pct','Teacher',0),make('vanilla_top5_pct','Vanilla student',1),make('standard_kd_top5_pct','Standard KD',2),make('df_mse_top5_pct','Data-free MSE',3),make('df_kl_top5_pct','Data-free KL',4)]}/>);}
 else if(action==='sigma-isac'){plots.push(<EvidencePlot key="sigma" title="RIS normalized gain by scan budget" xLabel="Time (s)" yLabel="Normalized gain" series={[make('ng_at_1','NG@1',0),make('ng_at_5','NG@5',1),make('ng_at_20','NG@20',2)]}/>);}
 else {const series=make('y',actionLabel(action),0);if(series.points.length)plots.push(<EvidencePlot key="trace" title={action==='cooperative'?'Relative phase sweep':action==='multi-select'?'Candidate RIS ranking':action==='single-beam'?'Array response':action==='phase-compare'?'Phase quantization comparison':'Simulation trace'} xLabel={action==='cooperative'||action==='single-beam'?'Angle (°)':action==='multi-select'?'Rank':action==='phase-compare'?'Bits':'Index / input'} yLabel={action==='cooperative'?'Gain (dB)':action==='multi-select'?'SNR (dB)':action==='single-beam'?'Response (dB)':'Model output'} series={[series]}/>)}
 if(action==='tracking'){const position=(x:string,y:string,label:string,i:number):Series=>({label,color:palette[i],points:trace.map(r=>({x:r[x],y:r[y]})).filter(p=>finite(p.x)&&finite(p.y))});const series=[position('true_x_m','true_y_m','Ground truth (evaluation only)',1),position('estimated_x_m','estimated_y_m','Estimated position',0)];if(series.some(s=>s.points.length))plots.push(<EvidencePlot key="trajectory" title="Position tracking" xLabel="X (m)" yLabel="Y (m)" series={series} sameScale/>)}
 }
 return plots.length?<div className="research-plots">{plots}</div>:null
}
export function ResearchResults({template,project,report,run,busy,onOpen,onRun,onValidate,onAttachModel}:{template:ReferenceTemplate|null;project:Project;report:ValidationReport|null;run:Evidence|null;busy:boolean;onOpen:()=>void;onRun:()=>void;onValidate:()=>void;onAttachModel:(model:unknown)=>void}){
 const checks=report?.checks??[];
 const genericML=run?isMLAction(run.action):!template&&project.nodes.some(n=>n.type==='ml-predictor');
 const mlData=isMLDataset(project.dataset)?project.dataset:undefined;
 const freshModel=run?.action==='ml-train'?run?.artifacts?.model:undefined;
 const warnings=Array.from(new Set([...strList(run?.warnings),...strList(report?.warnings)]));
 const metrics=Object.entries(run?.result??{}).filter(([,v])=>v===null||['string','number','boolean'].includes(typeof v));
 const metricPriority=['accuracy','precision_macro','recall_macro','f1_macro','mae','rmse','r2','predicted_azimuth_deg','geometric_azimuth_deg','native_applied_angle_deg','circular_angle_error_deg','predicted_snr_dB','geometric_snr_dB','snr_regret_dB','predicted_power_dBm','algorithm','task','train_rows','test_rows','predicted_rows','scored_rows','group_overlap','duplicate_feature_overlap','split_strategy','training_ms','inference_ms','inference_latency_ms_per_row','model_bytes','model_sha256'];
 if(genericML)metrics.sort(([a],[b])=>(metricPriority.includes(a)?metricPriority.indexOf(a):999)-(metricPriority.includes(b)?metricPriority.indexOf(b):999));
 const metricDisplay=(k:string,v:unknown)=>genericML&&typeof v==='number'&&['accuracy','precision_macro','recall_macro','f1_macro'].includes(k)?(v*100).toFixed(2)+'%':genericML&&k==='model_sha256'&&typeof v==='string'?v.slice(0,12)+'…':val(v);
 const slug=(template?.id??run?.action??'waveflow').replace(/[^a-zA-Z0-9_-]/g,'-');
 const rows=run?.rows??run?.result?.rows;
 const hasRun=!!run;
 const hasArtifacts=!!(run?.artifacts||run?.metadata||run?.training_trace);
 return <div className="research-view">
  <div className="research-heading"><div className="research-icon"><FlaskConical size={21}/></div><div><div className="reference-kicker">{genericML?'STANDALONE ML WORKSPACE':'REFERENCE & VALIDATION WORKSPACE'}</div><h2>{template?.title??(run?actionLabel(run.action):genericML?'ML Predictor':'Research results')}</h2><p>{genericML?'Train and evaluate on bounded generated or local tabular data, then reuse an explicitly attached frozen model. No dependency on external AI platforms.':template?.description??'Inspect reproducible evidence, formulas, and experimental results.'}</p></div><button className="research-button" onClick={onOpen}><BookOpen size={15}/> Templates</button></div>
  {template&&<div className="research-actions"><div><span className={'reference-badge '+validationClass(report)}>{validationLabel(report)}</span><span className="reference-hint">{report?report.modified?'Edited copy · original reference criteria':'Original reference configuration':'Run the reference check to compare calculated values.'}</span></div></div>}
  {template?.dataset_schema&&<section className="research-section dataset-note"><h3>{project.dataset?'Dataset attached':template.dataset_required?'Dataset required':'Optional external data'}</h3><p>{project.dataset?String(project.dataset.source_kind??'User-supplied dataset')+' · Source provenance is user-supplied; not independently authenticated.':template.dataset_instructions}</p>{template.dataset_url&&<a href={template.dataset_url} target="_blank" rel="noreferrer">Open dataset source <ExternalLink size={12}/></a>}<p>Use the Import dataset button above. Save project or Evidence JSON to preserve the exact input.</p></section>}
  {genericML&&<section className="research-section ml-model-note"><div className="research-section-title"><h3>Model and dataset</h3><span>{project.predictor_model?'Frozen model attached':'No model attached'}</span></div><p className="reference-hint">{mlData?mlData.rows.length+' rows · '+mlData.columns.length+' columns · '+datasetSourceLabel(mlData): 'No dataset attached.'} {project.predictor_model&&'Prediction uses the stored model parameters and preprocessing, without retraining.'}</p>
  {freshModel&&<div className="ml-model-actions"><button className="research-button reference-primary" disabled={busy||project.predictor_model===freshModel} onClick={()=>onAttachModel(freshModel)}><CheckCircle2 size={14}/> {project.predictor_model===freshModel?'Trained model attached':'Use trained model'}</button><button className="research-button" onClick={()=>saveFile('waveflow-'+String(freshModel.algorithm??'predictor')+'-model.json',JSON.stringify(freshModel,null,2))}><Download size={14}/> Export model JSON</button></div>}
  {!freshModel&&!project.predictor_model&&<p className="reference-hint">Train a model or import a standalone WaveFlow model JSON using the workflow bar. A model is only included in saved projects after explicit attachment.</p>}</section>}
  {report&&<section className="research-section validation-section"><div className="research-section-title"><h3><ClipboardCheck size={16}/> Validation report</h3><span>{report.status==='data_required'?'No data evaluated':report.status==='fixture_only'?'Analytical fixture · not measured data':`${checks.filter(checkPass).length} / ${checks.length} criteria passed`}</span></div>{report.modified&&<p className="edited-reference-note"><CircleAlert size={15}/> An edited copy was evaluated against the original reference. Passing checks does not establish general physical validity.</p>}<CheckTable checks={checks} observed/></section>}
  {!hasRun&&!report&&template&&<section className="research-section"><div className="research-section-title"><h3>Reference criteria</h3><span>Expected only</span></div><CheckTable checks={template.checks}/></section>}
  {!template&&!hasRun&&genericML&&<section className="research-start"><FlaskConical size={34}/><h3>Ready for ML</h3><p>Generate or import a dataset, configure the connected preprocessing and predictor, then use Train model or Run prediction above. Numeric features are required.</p></section>}
  {!template&&!hasRun&&!genericML&&<section className="research-start"><BookOpen size={34}/><h3>Load a reference experiment</h3><p>Select a packaged template to inspect reproducible inputs, sources, expected results and tolerances.</p><button className="research-button reference-primary" onClick={onOpen}>Browse templates</button></section>}
  {run&&<><section className="research-section"><div className="research-section-title"><h3><ActivityIcon/> {genericML?'Model evaluation':'Simulation outputs'}</h3><span>{actionLabel(run.action)}</span></div><div className="research-metrics">{metrics.map(([k,v])=><div key={k}><span>{k.replaceAll('_',' ')}</span><b title={k==='model_sha256'?String(v):undefined}>{metricDisplay(k,v)}</b></div>)}</div></section><EvidencePlots run={run}/>{run.phases&&<section className="research-section research-phase"><h3>RIS phase matrix</h3><PhaseGrid phases={run.phases}/></section>}<EvidenceRows rows={rows} title={genericML?'Predictions':'Detailed results'}/>{(!rows||['nazar-gnn','zakeri-kd','sigma-isac'].includes(run.action))&&run.trace&&<EvidenceRows rows={run.trace} title="Trace samples"/>}{run.training_trace&&<EvidenceRows rows={run.training_trace} title="Training trace"/>}</>}
  {(warnings.length||strList(template?.limitations).length||displayedSources(template).length)>0&&<section className="research-section evidence-notes"><h3>Reproducibility notes</h3>{displayedSources(template).length>0&&<><b>Source</b><div className="reference-sources">{sources(displayedSources(template))}</div></>}{(strList(template?.limitations).length||warnings.length)>0&&<><b>Assumptions &amp; limitations</b><ul className="reference-limitations">{[...strList(template?.limitations),...warnings].filter((v,i,a)=>a.indexOf(v)===i).map((w,i)=><li key={i}>{w}</li>)}</ul></>}</section>}
  {hasRun&&<section className="research-section evidence-exports"><div className="research-section-title"><h3><Download size={16}/> Reproduce or export</h3><span>Full precision in exported files</span></div><button className="research-button reference-primary" onClick={()=>saveFile(slug+'-evidence.json',JSON.stringify({template,project,report,run},null,2))}><Download size={14}/> Evidence JSON</button>{report&&<button className="research-button" onClick={()=>exportCSV(slug+'-validation.csv',checks)}><Download size={14}/> Validation CSV</button>}{rowsAsObjects(rows).length>0&&<button className="research-button" onClick={()=>exportCSV(slug+'-results.csv',rows)}><Download size={14}/> Results CSV</button>}{Array.isArray(run.trace)&&run.trace.length>0&&<button className="research-button" onClick={()=>exportCSV(slug+'-trace.csv',run.trace)}><Download size={14}/> Trace CSV</button>}{Array.isArray(run.point_cloud)&&run.point_cloud.length>0&&<button className="research-button" onClick={()=>exportCSV(slug+'-point-cloud.csv',run.point_cloud)}><Download size={14}/> Point cloud CSV</button>}{hasArtifacts&&<button className="research-button" onClick={()=>saveFile(slug+'-artifacts.json',JSON.stringify(run.artifacts??{metadata:run.metadata,training_trace:run.training_trace,dataset_provenance:run.dataset_provenance},null,2))}><Download size={14}/> Model &amp; dataset artifacts</button>}<p className="reference-hint">The evidence bundle contains the exact project, reference (if any), and returned outputs. Export the project separately from the toolbar to reload it in Studio.</p></section>}
 </div>
}
// Dataset inspection is independent of model training; it always displays the
// exact table attached to the current project rather than an edited generator.
export function DatasetViewer({dataset,busy,canConfigure,onConfigure,onGenerate,onImport}:{dataset?:MLDataset;busy:boolean;canConfigure:boolean;onConfigure:()=>void;onGenerate?:()=>void;onImport:()=>void}){
 const [page,setPage]=useState(0),[column,setColumn]=useState('');
 const pageSize=25,total=dataset?.rows.length??0,pages=Math.max(1,Math.ceil(total/pageSize)),shownPage=Math.min(page,pages-1);
 const suggestion=suggestedDatasetConfig(dataset);
 const effective=dataset?.columns.includes(column)?column:suggestion?.target??(dataset?.columns.includes('best_angle')?'best_angle':dataset?.columns[0]??'');
 const categorical=(suggestion?.task==='classification'&&effective===suggestion.target)||/^ris\d+_(engine|fallback)$/.test(effective);
 useEffect(()=>{setPage(0);setColumn('')},[dataset]);
 const values=useMemo(()=>dataset?dataset.rows.map(r=>r[dataset.columns.indexOf(effective)]):[],[dataset,effective]);
 const stats=useMemo(()=>{
  if(!values.length)return null;
  const numeric=!categorical&&values.every(finite);
  if(numeric){
   const a=values as number[],min=Math.min(...a),max=Math.max(...a),mean=a.reduce((sum,v)=>sum+v,0)/a.length,std=Math.sqrt(a.reduce((sum,v)=>sum+(v-mean)**2,0)/a.length);
   const n=min===max?1:10,counts=new Array(n).fill(0) as number[];
   for(const v of a)counts[min===max?0:Math.min(n-1,Math.floor((v-min)/(max-min)*n))]++;
   return {numeric,min,max,mean,std,counts,labels:counts.map((_,i)=>min===max?val(min):val(min+(max-min)*i/n)+' – '+val(min+(max-min)*(i+1)/n)),unique:new Set(a).size};
  }
  const categories=new Map<string,number>();for(const v of values)categories.set(String(v),(categories.get(String(v))??0)+1);
  const most=Array.from(categories).sort((a,b)=>b[1]-a[1]).slice(0,12);
  return {numeric,counts:most.map(v=>v[1]),labels:most.map(v=>v[0]),unique:categories.size};
 },[values,categorical]);
 const provenance=datasetProvenance(dataset),parameters=provenance.parameters&&typeof provenance.parameters==='object'&&!Array.isArray(provenance.parameters)?Object.entries(provenance.parameters):[];
 const warnings=Array.isArray(provenance.warnings)?provenance.warnings.filter(v=>typeof v==='string'):[];
 const entries=(v:unknown):[string,unknown][]=>v&&typeof v==='object'&&!Array.isArray(v)?Object.entries(v):[];
 const engineCounts=entries(provenance.engine_counts),fallbackCounts=entries(provenance.fallback_counts);
 const candidates=Array.isArray(provenance.candidates)?provenance.candidates.filter(c=>c&&typeof c==='object'&&Number.isInteger(c.index)&&typeof c.name==='string'):[];
 const scene=provenance.scene&&typeof provenance.scene==='object'&&!Array.isArray(provenance.scene)?provenance.scene as Record<string,unknown>:null;
 const sceneNodes=Array.isArray(scene?.nodes)?scene.nodes.filter(n=>n&&typeof n==='object'):[];
 const canvas=provenance.mode==='canvas'||suggestion?.canvas;
 return <div className="research-view dataset-view">
  <div className="research-heading"><div className="research-icon dataset-icon"><Database size={21}/></div><div><div className="reference-kicker">LOCAL DATA WORKSPACE</div><h2>Dataset viewer</h2><p>Inspect full-precision generated or imported rows before training the ML Predictor.</p></div></div>
  {!dataset?<div className="research-start"><Database size={34}/><h3>No dataset attached</h3><p>Run the Dataset Generator or import a local CSV or WaveFlow dataset JSON. Then wire the source through Preprocessing to ML Predictor.</p><div className="ml-model-actions">{onGenerate&&<button className="research-button dataset-primary" disabled={busy} onClick={onGenerate}><Play size={14}/> Run generator</button>}<button className="research-button" disabled={busy} onClick={onImport}><FolderOpen size={14}/> Load CSV</button></div></div>:<>
   <section className="research-section dataset-summary"><div className="research-section-title"><h3><CheckCircle2 size={16}/> Attached dataset snapshot</h3><span className="dataset-source">{datasetSourceLabel(dataset)}</span></div>
    <div className="research-metrics"><div><span>ROWS</span><b>{total.toLocaleString()}</b></div><div><span>COLUMNS</span><b>{dataset.columns.length}</b></div>{typeof provenance.mode==='string'&&<div><span>BUILDER</span><b>{provenance.mode}</b></div>}{typeof (provenance.parameters as any)?.seed==='number'&&<div><span>GENERATION SEED</span><b>{(provenance.parameters as any).seed}</b></div>}</div>
    <p className="reference-hint">The table is attached to the project and available to the connected ML Predictor. Editing geometry, wiring, simulation setup or generator properties does not change these rows; rerun generation explicitly. An attached frozen model is unchanged.</p>
    {dataset.source_kind==='generated-rf'&&<p className="edited-reference-note"><CircleAlert size={15}/> Simulation-produced RF data, not measured hardware data. The recorded metadata describes the generated snapshot and is not independently authenticated after import.</p>}
    {typeof provenance.target_semantics==='string'&&<p className="reference-hint"><b>Target:</b> {String(provenance.target??'best_angle')} · {provenance.target_semantics}</p>}
    {typeof provenance.fingerprint==='string'&&<p className="reference-hint dataset-hash" title={provenance.fingerprint}><b>Fingerprint:</b> {provenance.fingerprint}</p>}
    {typeof provenance.scene_fingerprint==='string'&&<p className="reference-hint dataset-hash" title={provenance.scene_fingerprint}><b>Scene fingerprint:</b> {provenance.scene_fingerprint}</p>}
    {canvas&&engineCounts.length>0&&<div className="dataset-engine-evidence"><b>Actual native engine · link evaluations</b><div className="research-metrics">{engineCounts.map(([k,v])=><div key={k}><span>{k.toUpperCase()}</span><b>{val(v)}</b></div>)}</div><p className="reference-hint">Per-panel engine codes: 0 = LightRIS, 1 = SimRIS. Fallback flag: 1 = fallback.</p>{fallbackCounts.length>0?<><b>Fallback reasons</b><ul className="reference-limitations">{fallbackCounts.map(([k,v])=><li key={k}>{k} · {val(v)} evaluations</li>)}</ul></>:<p className="reference-hint">No native engine fallback recorded.</p>}</div>}
    {canvas&&candidates.length>0&&<div className="dataset-engine-evidence"><b>Candidate class mapping</b><div className="candidate-tags">{candidates.map((c,i)=><span key={i}>{c.index} · {c.name}</span>)}</div><p className="reference-hint">best_ris_index is zero-based; each candidate is a separate AP → RIS → UE path.</p></div>}
    {scene&&<details className="dataset-parameters dataset-scene"><summary>Recorded canvas scene</summary>{sceneNodes.length>0&&<div className="evidence-table"><table aria-label="Recorded canvas positions"><thead><tr><th>Component</th><th>Type</th><th>X (m)</th><th>Y (m)</th><th>Z (m)</th></tr></thead><tbody>{sceneNodes.map((n,i)=><tr key={i}><td>{val(n.name??n.id)}</td><td>{val(n.type)}</td><td>{val(n.x)}</td><td>{val(n.y)}</td><td>{val(n.z)}</td></tr>)}</tbody></table></div>}<p className="reference-hint">Original physical coordinates, RF component parameters, wiring, engine settings and endpoint selection. The variation parameters below define how each row changes this scene.</p><details className="dataset-scene-json"><summary>Full scene metadata (JSON)</summary><pre>{JSON.stringify(scene,null,2)}</pre></details></details>}
    {parameters.length>0&&<details className="dataset-parameters"><summary>Recorded generation parameters</summary><div className="dataset-param-list">{parameters.map(([k,v])=><div key={k}><span>{k}</span><b>{val(v)}</b></div>)}</div></details>}
    <div className="ml-model-actions"><button className="research-button reference-primary" disabled={busy} onClick={()=>saveFile('waveflow-dataset.csv',exportDatasetCSV(dataset),'text/csv;charset=utf-8')}><Download size={14}/> Export dataset CSV</button><button className="research-button" disabled={busy} onClick={()=>saveFile('waveflow-dataset.json',JSON.stringify(dataset,null,2))}><Download size={14}/> Export dataset JSON</button></div>
    <p className="reference-hint">CSV retains numeric precision for ML import; JSON and Save project preserve provenance and unmodified string values. CSV protects spreadsheet-formula-like text with a leading apostrophe.</p>
   </section>
   {suggestion&&<section className="research-section dataset-config"><div className="research-section-title"><h3>{suggestion.canvas?'Canvas prediction columns':'Beam regression columns'}</h3><span>{suggestion.canvas?suggestion.task==='classification'?'RIS class index':'Absolute azimuth (°)':'Local deflection (°)'}</span></div>
    <p className="reference-hint"><b>Target:</b> {suggestion.target} · Recommended feature columns: {suggestion.features.join(', ')}.</p>
    <p className="edited-reference-note"><CircleAlert size={15}/>{suggestion.canvas?'Known-position surrogate: only use these features when position and RF settings are independently available at inference. Do not use best_ris_index, beam azimuth or per-panel SNR/power/steering metrics as inputs. These labels are native geometry/engine outputs, not measured beams or results of an exhaustive angle scan. Multi-RIS class labels compare separately simulated paths, not coherent combining.':' Only use inputs independently available at prediction time. UE coordinates, departure-angle trig and oracle/aligned-beam RF metrics may expose the target. The cross-builder preset assumes independently measured d_ris_ue. Do not mix signed and unsigned target modes. Never treat best_angle as absolute azimuth. Held-out geometric labels alone do not prove improved physical beams.'}</p>
    {suggestion.canvas&&suggestion.task==='classification'&&new Set(dataset.rows.map(r=>r[dataset.columns.indexOf(suggestion.target)])).size<2&&<p className="edited-reference-note"><CircleAlert size={15}/> Only one RIS class appears in these rows. Vary the position range or topology before training a classifier.</p>}
    <button className="research-button" disabled={busy||!canConfigure} onClick={onConfigure}>Use suggested features</button>
    {!canConfigure&&<p className="reference-hint">To apply these columns, use one ML Predictor without an attached frozen model or absolute-azimuth controller.</p>}
   </section>}
   {warnings.length>0&&<section className="research-section"><h3>Generation notes</h3><ul className="reference-limitations">{warnings.map((v,i)=><li key={i}>{v}</li>)}</ul></section>}
   {stats&&<section className="research-section dataset-stats"><div className="research-section-title"><h3>Column distribution</h3><span>{stats.numeric?'Numeric':'Categorical / mixed'}</span></div><label className="dataset-column-label">Inspect column <select aria-label="Inspect dataset column" value={effective} onChange={e=>setColumn(e.target.value)}>{dataset.columns.map(c=><option key={c}>{c}</option>)}</select></label>
    <div className="research-metrics"><div><span>COUNT</span><b>{values.length}</b></div><div><span>DISTINCT</span><b>{stats.unique}</b></div>{stats.numeric&&<><div><span>MIN</span><b>{val(stats.min)}</b></div><div><span>MAX</span><b>{val(stats.max)}</b></div><div><span>MEAN</span><b>{val(stats.mean)}</b></div><div><span>STD DEV (population)</span><b>{val(stats.std)}</b></div></>}</div>
    <div className="dataset-histogram" role="img" aria-label={effective+' distribution'}>
      {stats.counts.map((n,i)=>{const label=effective==='best_ris_index'&&candidates.length?candidates.find(c=>String(c.index)===stats.labels[i])?.name??stats.labels[i]:stats.labels[i];return <div className="dataset-bin" key={i} title={label+': '+n}><span>{n}</span><div className="dataset-track"><i style={{height:(n/Math.max(1,...stats.counts)*100)+'%'}}/></div><small>{label}</small></div>})}
    </div><p className="reference-hint">{stats.numeric?'Equal-width bins across the observed range.':'Up to 12 most frequent categories.'} Hover a bar for its bin and count.</p>
   </section>}
   <section className="research-section dataset-rows"><div className="research-section-title"><h3>Dataset rows</h3><span>{total.toLocaleString()} × {dataset.columns.length}</span></div><div className="evidence-table dataset-table"><table aria-label="Attached dataset rows"><thead><tr><th>#</th>{dataset.columns.map(c=><th key={c}>{c}</th>)}</tr></thead><tbody>{dataset.rows.slice(shownPage*pageSize,(shownPage+1)*pageSize).map((row,i)=><tr key={i}><td>{shownPage*pageSize+i+1}</td>{row.map((v,j)=><td key={j} title={String(v)}>{val(v)}</td>)}</tr>)}</tbody></table></div>
    <div className="dataset-pagination"><button className="research-button" aria-label="Previous dataset page" disabled={shownPage===0} onClick={()=>setPage(p=>Math.max(0,p-1))}><ChevronLeft size={14}/> Previous</button><span>Rows {shownPage*pageSize+1}–{Math.min(total,(shownPage+1)*pageSize)} of {total} · Page {shownPage+1}/{pages}</span><button className="research-button" aria-label="Next dataset page" disabled={shownPage>=pages-1} onClick={()=>setPage(p=>Math.min(pages-1,p+1))}>Next <ChevronRight size={14}/></button></div>
    <p className="reference-hint">Preview values are rounded for readability; full values are in the export and project.</p>
   </section>
  </>}
 </div>
}
function ActivityIcon(){return <CheckCircle2 size={16}/>}
