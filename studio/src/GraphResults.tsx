import React,{useState} from 'react';
import {Activity,CheckCircle2,Download,Workflow} from 'lucide-react';
import {catalog,exportDatasetCSV,isMLDataset,type Project} from './model';
import {saveFile} from './Research';
import {IQArtifact,iqArtifactDescription} from './IQArtifact';

type Artifact={kind:string;value:unknown};
type ExecutedNode={id:string;name:string;type:string;outputs:Record<string,Artifact>;summary:Record<string,unknown>};
export interface GraphRun {
 action:'graph-run';
 result:Record<string,unknown>;
 graph:{order:string[];nodes:ExecutedNode[];edges:unknown[]};
 warnings?:string[];
}

const MAX_PREVIEW_ROWS=8;
const object=(v:unknown):Record<string,unknown>|undefined=>v&&typeof v==='object'&&!Array.isArray(v)?v as Record<string,unknown>:undefined;
const scalar=(v:unknown)=>v===null||['string','number','boolean'].includes(typeof v);
const label=(s:string)=>s.replaceAll('_',' ');
const display=(v:unknown):string=>typeof v==='number'?Number.isFinite(v)?Number(v.toPrecision(7)).toString():'—':v===null?'—':String(v);
const slug=(s:string)=>s.replace(/[^a-zA-Z0-9_-]/g,'-');
/** Research plots are driven only by the graph's emitted result artifact. */
export function graphResearchResult(graphRun:GraphRun,action?:string,resultNodeId?:string):Record<string,any>|undefined{
 const candidates=graphRun.graph.nodes.flatMap(node=>Object.values(node.outputs??{}).filter(a=>a.kind==='research-result').map(a=>({id:node.id,value:object(a.value)}))).filter(c=>c.value&&typeof c.value.action==='string'&&object(c.value.result)&&(!action||c.value.action===action));
 // A published reference declares the expected result node. Edited standalone
 // graphs can substitute a matching result-producing node if it is unique.
 return (resultNodeId?candidates.find(c=>c.id===resultNodeId)?.value:undefined)??(candidates.length===1?candidates[0].value:undefined);
}

function artifactData(a:Artifact){
 const value=object(a.value);
 if(isMLDataset(value))return value;
 const nested=object(value?.dataset);
 if(isMLDataset(nested))return nested;
 return undefined;
}
function artifactModel(a:Artifact){
 const value=object(a.value);
 const candidates=[value,object(value?.model),object(object(value?.artifacts)?.model)];
 return candidates.find(v=>v?.schema==='waveflow-predictor-v1');
}
function artifactDescription(a:Artifact){
 const table=artifactData(a);
 if(table)return table.rows.length+' rows × '+table.columns.length+' columns';
 const iq=iqArtifactDescription(a.kind,a.value);if(iq)return iq;
 if(Array.isArray(a.value))return a.value.length+' values';
 if(object(a.value)){
  const n=Object.keys(a.value as Record<string,unknown>).length;
  return n+' fields';
 }
 return scalar(a.value)?display(a.value):'Structured value';
}
function ArtifactView({name,a,nodeId,onAttach}:{name:string;a:Artifact;nodeId:string;onAttach?:(value:unknown)=>void}){
 const [expanded,setExpanded]=useState(false);
 const data=artifactData(a),model=artifactModel(a),base=slug('waveflow-'+nodeId+'-'+name);
 // Render only a bounded preview. Full values remain untouched in the export.
 const preview=expanded&&!data?JSON.stringify(a.value,null,2):'';
 return <div className="graph-artifact">
  <button className="graph-artifact-toggle" type="button" onClick={()=>setExpanded(v=>!v)} aria-expanded={expanded}>
   <span>{expanded?'−':'+'} <b>{name}</b><small>{a.kind}</small></span><span>{artifactDescription(a)}</span>
  </button>
  {expanded&&<div className="graph-artifact-body">
   <IQArtifact kind={a.kind} value={a.value} base={base}/>
   {data?<><div className="graph-table-wrap"><table><thead><tr>{data.columns.map(c=><th key={c}>{c}</th>)}</tr></thead><tbody>{data.rows.slice(0,MAX_PREVIEW_ROWS).map((r,i)=><tr key={i}>{r.map((v,k)=><td key={k}>{display(v)}</td>)}</tr>)}</tbody></table></div><p>Preview: {Math.min(MAX_PREVIEW_ROWS,data.rows.length)} / {data.rows.length} rows. Export contains all rows and full precision.</p></>:<>{iqArtifactDescription(a.kind,a.value)?<details className="graph-summary-details"><summary>Raw artifact preview (JSON)</summary><pre>{preview.length>16000?preview.slice(0,16000)+'\n… (preview truncated)':preview}</pre></details>:<pre>{preview.length>16000?preview.slice(0,16000)+'\n… (preview truncated)':preview}</pre>}{preview.length>16000&&<p>Export the artifact to inspect the complete value.</p>}</>}
   <div className="graph-export-actions">
    <button className="research-button" onClick={()=>saveFile(base+'.json',JSON.stringify(a,null,2))}><Download size={13}/> Export artifact JSON</button>
    {data&&<><button className="research-button" onClick={()=>saveFile(base+'-dataset.json',JSON.stringify(data,null,2))}><Download size={13}/> Export dataset JSON</button><button className="research-button" onClick={()=>saveFile(base+'-dataset.csv',exportDatasetCSV(data),'text/csv;charset=utf-8')}><Download size={13}/> Export dataset CSV</button></>}
    {model&&<><button className="research-button" onClick={()=>saveFile(base+'-model.json',JSON.stringify(model,null,2))}><Download size={13}/> Export frozen model</button>{onAttach&&<button className="research-button reference-primary" onClick={()=>onAttach(model)} title="Attach to this predictor in predict mode; invalidates graph results; export evidence first if needed">Use model in project</button>}</>}
   </div>
  </div>}
 </div>
}

export function GraphResults({graphRun,project,busy,onRun,onAttachModel}:{graphRun:GraphRun|null;project:Project;busy:boolean;onRun:()=>void;onAttachModel:(nodeId:string,value:unknown)=>void}){
 const trace=graphRun?.graph.nodes??[];
 const result=graphRun?.result??{};
 return <div className="graph-view research-view">
  <div className="research-heading"><div className="research-icon"><Workflow size={22}/></div><div><div className="reference-kicker">COMPONENT EXECUTION WORKSPACE</div><h2>Graph results</h2><p>Execute the directed, typed component graph on the Python backend. Inspect actual node outputs and export the exact evidence.</p></div>{graphRun&&<button className="research-button reference-primary" onClick={()=>saveFile(slug(project.name)+'-graph-evidence.json',JSON.stringify({project,run:graphRun},null,2))}><Download size={15}/> Export graph evidence</button>}</div>
  {project.referenceTemplateId&&<section className="research-section graph-warnings"><h3>Reference copy</h3><p>This reference uses the same typed component runtime as every editable graph. Research results come from a research-result output artifact; Validate results compares that output against the frozen reference criteria.</p></section>}
  {!graphRun?<section className="research-start"><Workflow size={36}/><h3>No current graph result</h3><p>Build a directed component graph or load the Component graph preset, then run it. Editing the project invalidates the previous trace. Frozen reference criteria remain independent of the component execution path.</p><button className="research-button reference-primary" disabled={busy||!project.nodes.length} onClick={onRun}>{busy?'Executing…':'Execute current graph'}</button></section>:<>
   <section className="research-section graph-summary"><div className="research-section-title"><h3><CheckCircle2 size={16}/> Completed execution</h3><span>Backend trace · current project</span></div><div className="research-metrics"><div><span>Executed components</span><b>{display(result.executed_nodes??trace.length)}</b></div><div><span>Connections</span><b>{display(result.edges??graphRun.graph.edges?.length??0)}</b></div>{Object.entries(result).filter(([k,v])=>!['executed_nodes','edges'].includes(k)&&scalar(v)).map(([k,v])=><div key={k}><span>{label(k)}</span><b>{display(v)}</b></div>)}</div><p className="graph-order">{graphRun.graph.order.map((id,i)=><React.Fragment key={id}>{i>0&&<span aria-hidden="true"> → </span>}<b>{id}</b></React.Fragment>)}</p></section>
   {graphRun.warnings?.length?<section className="research-section graph-warnings"><h3>Execution notes</h3><ul>{graphRun.warnings.map((warning,i)=><li key={i}>{warning}</li>)}</ul></section>:null}
   <GraphTrace graph={graphRun.graph} project={project} onAttachModel={onAttachModel}/>
   <section className="research-section evidence-notes"><h3><Activity size={15}/> Execution scope</h3><p>Graph outputs report the configured simulation and explicit sensor/ML assumptions, not proof of measured hardware performance. The frozen reference criteria are separate from the graph outputs.</p></section>
  </>}
 </div>
}

/** Shared artifact inspector, read-only when no model attachment callback is supplied. */
export function GraphTrace({graph,project,onAttachModel}:{graph:GraphRun["graph"];project:Project;onAttachModel?:(nodeId:string,value:unknown)=>void}){
 const trace=graph.nodes;
 return <>
   <div className="graph-section-title"><h3>Execution trace</h3><span>Dependency order · expand an output to inspect</span></div>
   {trace.map((node,i)=>{
    const summary=object(node.summary)??{};
    const scalars=Object.entries(summary).filter(([,v])=>scalar(v));
    const details=Object.fromEntries(Object.entries(summary).filter(([,v])=>!scalar(v)));
    const outputs=Object.entries(node.outputs??{});
    return <section className="research-section graph-node" key={node.id} data-node-id={node.id}>
     <div className="graph-node-header"><div className="graph-step">{String(i+1).padStart(2,'0')}</div><div><h3>{node.name}</h3><span>{catalog(node.type as Parameters<typeof catalog>[0])?.label??node.type}</span></div><span className="graph-complete"><CheckCircle2 size={14}/> Executed</span></div>
     {!!scalars.length&&<dl className="graph-node-summary">{scalars.map(([k,v])=><div key={k}><dt>{label(k)}</dt><dd>{display(v)}</dd></div>)}</dl>}
     {!!Object.keys(details).length&&<details className="graph-summary-details"><summary>Additional node evidence</summary><pre>{JSON.stringify(details,null,2).slice(0,16000)}</pre></details>}
     {outputs.length?<div className="graph-node-artifacts">{outputs.map(([name,a])=><ArtifactView name={name} a={a} nodeId={node.id} key={name} onAttach={onAttachModel&&node.type==='ml-predictor'&&!project.edges.some(e=>e.source===node.id&&project.nodes.some(n=>n.id===e.target&&n.type==='csi-policy'))?value=>onAttachModel(node.id,value):undefined}/>)}</div>:<p className="graph-node-no-output">No outgoing artifact — scene component or terminal sink. Inspect the summary and exported evidence.</p>}
    </section>
   })}
 </>;
}
