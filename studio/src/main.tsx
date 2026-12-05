import React,{useCallback,useEffect,useMemo,useRef,useState} from 'react';
import {createRoot} from 'react-dom/client';
import {ReactFlow,ReactFlowProvider,Background,Controls,MiniMap,Handle,Position,applyNodeChanges,useReactFlow,useNodesState,type Node,type Edge,type Connection,type NodeProps} from '@xyflow/react';
import {Activity,ArrowDownToLine,ArrowUpFromLine,Box,ChevronDown,ChevronRight,Circle,ClipboardList,Code2,Crosshair,Database,Download,Eye,File,FolderOpen,Grid2X2,Layers,Maximize2,Menu,Minus,Moon,Play,Plus,Radio,Redo2,RotateCcw,Search,Settings as SettingsIcon,SquareTerminal,Sun,Trash2,Undo2,Wifi,X} from 'lucide-react';
import '@xyflow/react/dist/style.css';
import './style.css';
import {ProjectWizard} from './ProjectWizard';
import {appUrl,classicUrl} from './urls';
import {CATALOG,COLORS,catalog,createComponent,makeLink,parseProject,preset,validConnection,isMLDataset,isMLAction,parseMLCSV,parseMLDataset,parsePredictorArtifact,ML_ALGORITHMS,DATASET_MODES,datasetSourceLabel,suggestedDatasetConfig,rawCSIColumns,csiDatasetColumns,type MLDataset,type Component,type Domain,type Kind,type Link,type Project,type Settings} from './model';
const Scene3D=React.lazy(()=>import('./Scene3D'));
import {Plot,PhaseGrid,DataTable,asPoints,fmt} from './Charts';
import {TemplateLibrary,ResearchResults,DatasetViewer,getReferenceTemplate,RESEARCH_ACTIONS,actionLabel,saveFile,validationLabel,validationClass,type ReferenceTemplate,type ValidationReport} from './Research';
import {BookOpen,ClipboardCheck,FlaskConical} from 'lucide-react';
type Result=Record<string,any>;
type Dock='Terminal'|'Metrics'|'Phase matrix'|'Beam sweep'|'Waveform'|'Spectrum'|'Constellation'|'Paths'|'RF cascade'|'Diagnostics';
type View='Schematic'|'Environment 2D'|'Scene 3D'|'Research results'|'Dataset';
type NodeData={component:Component};
const actions=['connect','direct','sweep','paths','waveform','cascade'];
const dockTabs:Dock[]=['Terminal','Metrics','Phase matrix','Beam sweep','Waveform','Spectrum','Constellation','Paths','RF cascade','Diagnostics'];
const iconFor=(kind:Kind)=>['ap','rf-source'].includes(kind)?<Radio size={16}/>:kind==='ris'?<Grid2X2 size={15}/>:kind==='ue'||kind==='rf-receiver'?<Wifi size={16}/>:kind==='wall'?<Minus size={16}/>:['ml','ml-predictor'].includes(kind)?<Activity size={16}/>:['data-input','dataset-generator'].includes(kind)?<Database size={16}/>:kind==='prediction-output'?<ClipboardList size={16}/>:kind==='lidar'||kind==='radar'?<Crosshair size={16}/>:kind==='human'?<Circle size={14}/>:kind==='controller'?<SettingsIcon size={16}/>:<Box size={15}/>;
const getProject=(p:Project)=>{const get=(kind:'ap'|'ris'|'ue')=>p.nodes.find(n=>n.type===kind&&(n.name===p.selection?.[kind]||n.id===p.selection?.[kind]))?.name??p.nodes.find(n=>n.type===kind)?.name??'';return{ap:get('ap'),ris:get('ris'),ue:get('ue')}};
const nodeColor=(n:Component)=>n.type==='ml-predictor'?'#905ad8':['data-input','dataset-generator'].includes(n.type)?'#c78d29':n.type==='prediction-output'?'#189b83':n.type==='ris'?'#169b88':n.type==='ue'?'#dcad4c':catalog(n.type).planned?'#9a73cd':n.type==='wall'?'#8396a5':'#2c86ad';
function ComponentNode({data,selected}:NodeProps<Node<NodeData>>){
 const n=data.component, entry=catalog(n.type),ins=entry.ports.filter(p=>p.dir==='in'),outs=entry.ports.filter(p=>p.dir==='out');
 return <div className={`component-node ${selected?'selected':''} ${entry.planned?'planned':''}`} style={{'--node-color':nodeColor(n)} as React.CSSProperties}>
  <header><span className="node-symbol">{iconFor(n.type)}</span><div><b>{n.name}</b><small>{entry.label}</small></div>{entry.planned&&<span className="planned-tag">PLAN</span>}</header>
  <div className="node-info">{n.type==='ris'?`${n.params.arraySize}×${n.params.arraySize} · ${n.params.bits} bit`:n.type==='ap'||n.type==='rf-source'?`${n.params.freqGHz} GHz · ${n.params.powerDbm} dBm`:['amp','filter','attenuator'].includes(n.type)?`${n.params.gainDb} dB · NF ${n.params.noiseFigureDb} dB`:n.type==='dataset-generator'?(n.params.mode==='csi-time-series'?`CSI · ${n.params.trajectoryCount??6} × ${n.params.samples} frames`:`${n.params.mode} · ${n.params.samples} rows`):entry.description}</div>
  <div className="node-ports"><div>{ins.map(p=><div className="port-row" key={p.id}><Handle type="target" id={p.id} position={Position.Left} style={{top:'auto',left:-5,background:COLORS[p.domain],borderColor:COLORS[p.domain]}}/><span>{p.label}</span></div>)}</div><div>{outs.map(p=><div className="port-row right" key={p.id}><span>{p.label}</span><Handle type="source" id={p.id} position={Position.Right} style={{top:'auto',right:-5,background:COLORS[p.domain],borderColor:COLORS[p.domain]}}/></div>)}</div></div>
 </div>
}
const nodeTypes={component:ComponentNode};
function nearestEdge(clientX:number,clientY:number,tolerance=13){
 let best:{id:string;dist:number}|null=null;
 document.querySelectorAll<SVGPathElement>('.react-flow__edge .react-flow__edge-path').forEach(path=>{
 const id=path.closest('.react-flow__edge')?.getAttribute('data-id');const matrix=path.getScreenCTM();if(!id||!matrix)return;
 const length=path.getTotalLength(),count=Math.max(5,Math.ceil(length/8));
 for(let i=0;i<=count;i++){const p=path.getPointAtLength(i*length/count).matrixTransform(matrix);const d=Math.hypot(p.x-clientX,p.y-clientY);if(d<=tolerance&&(!best||d<best.dist))best={id,dist:d}}
 });return (best as {id:string;dist:number}|null)?.id;
}
function Schematic({project,selected,onSelect,commit,onAdd,onInvalid,snap,dark}:{project:Project;selected:string|null;onSelect:(s:string|null)=>void;commit:(p:Project)=>void;onAdd:(kind:Kind,dx:number,dy:number,edge?:string)=>void;onInvalid:(msg:string)=>void;snap:boolean;dark:boolean}){
 const flow=useReactFlow();const prevCount=useRef(project.nodes.length);const [highlight,setHighlight]=useState<string|undefined>();const [nodes,setNodes,onNodesChange]=useNodesState<Node<NodeData>>([]);
 useEffect(()=>setNodes(project.nodes.map(n=>({id:n.id,position:{x:n.dx,y:n.dy},type:'component',data:{component:n},selected:n.id===selected}))),[project.nodes,selected,setNodes]);
 useEffect(()=>{if(project.nodes.length>prevCount.current){const timer=window.setTimeout(()=>flow.fitView({padding:.2,maxZoom:1.1}),80);prevCount.current=project.nodes.length;return()=>window.clearTimeout(timer)}prevCount.current=project.nodes.length},[project.nodes.length,flow]);
 const edges:Edge[]=project.edges.map(e=>({id:e.id,source:e.source,target:e.target,sourceHandle:e.sourceHandle,targetHandle:e.targetHandle,type:'smoothstep',animated:e.id===highlight,style:{stroke:e.id===highlight?'#e6ac45':COLORS[(e.sourceHandle.split('-')[0]) as Domain]||'#708392',strokeWidth:e.id===highlight?3:1.9},label:e.id===highlight?'Insert component':undefined}));
 const isValid=(c:any)=>validConnection(project,c);
 const connect=(c:Connection)=>{if(!validConnection(project,c)){onInvalid('Connection rejected: port type, direction, duplicate or RF cycle.');return}commit({...project,edges:[...project.edges,makeLink(c.source,c.target,c.sourceHandle!,c.targetHandle!)]})};
 const onDrop=(event:React.DragEvent)=>{event.preventDefault();const type=event.dataTransfer.getData('application/waveflow-type') as Kind;if(!CATALOG.some(c=>c.type===type))return;const point=flow.screenToFlowPosition({x:event.clientX,y:event.clientY});onAdd(type,snap?Math.round(point.x/16)*16:point.x,snap?Math.round(point.y/16)*16:point.y,nearestEdge(event.clientX,event.clientY));setHighlight(undefined)};
 return <div className="schematic" onDrop={onDrop} onDragOver={e=>{e.preventDefault();e.dataTransfer.dropEffect='copy';setHighlight(nearestEdge(e.clientX,e.clientY));}} onDragLeave={()=>setHighlight(undefined)}>
  <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} onNodesChange={onNodesChange} onNodeClick={(_,n)=>onSelect(n.id)} onPaneClick={()=>onSelect(null)} onNodeDragStop={(_,n)=>commit({...project,nodes:project.nodes.map(v=>v.id===n.id?{...v,dx:n.position.x,dy:n.position.y}:v)})} onConnect={connect} isValidConnection={isValid} onDelete={({nodes:ns,edges:eds})=>{const ids=new Set(ns.map(n=>n.id)),edgeIds=new Set(eds.map(e=>e.id));commit({...project,nodes:project.nodes.filter(n=>!ids.has(n.id)),edges:project.edges.filter(e=>!edgeIds.has(e.id)&&!ids.has(e.source)&&!ids.has(e.target))});if(ids.size)onSelect(null)}} onConnectEnd={(_,state)=>{if(!state.isValid&&state.toHandle)onInvalid('Connection rejected: incompatible or duplicated ports.')}} snapToGrid={snap} snapGrid={[16,16]} minZoom={.2} maxZoom={2.5} fitView fitViewOptions={{padding:.2,maxZoom:1.1}} colorMode={dark?'dark':'light'} proOptions={{hideAttribution:true}}>
  <Background gap={16} size={1} color={dark?'#375065':'#c6d2db'}/><Controls showInteractive={false}/><MiniMap className="flow-mini" nodeColor={n=>nodeColor((n.data as NodeData).component)} maskColor={dark?'#091b2c99':'#d9e5ed99'} pannable zoomable/>
  </ReactFlow>
  <div className="canvas-hint"><span>SCHEMATIC</span> · drag blocks from the library · scroll to zoom · connect matching ports</div>
 </div>
}
function Spatial({project,select,onSelect,onMove,path,dark}:{project:Project;select:string|null;onSelect:(id:string|null)=>void;onMove:(id:string,x:number,y:number)=>void;path:string[];dark:boolean}){
 const ref=useRef<SVGSVGElement>(null);const [drag,setDrag]=useState<{id:string,x:number,y:number}|null>(null);const physical=project.nodes.filter(n=>['ap','ris','ue','wall','human','lidar','camera','radar'].includes(n.type));
 const minX=Math.min(-1,...physical.map(n=>n.x),...physical.filter(n=>n.type==='wall').map(n=>Number(n.params.endX))),maxX=Math.max(10,...physical.map(n=>n.x),...physical.filter(n=>n.type==='wall').map(n=>Number(n.params.endX))),minY=Math.min(-1,...physical.map(n=>n.y),...physical.filter(n=>n.type==='wall').map(n=>Number(n.params.endY))),maxY=Math.max(10,...physical.map(n=>n.y),...physical.filter(n=>n.type==='wall').map(n=>Number(n.params.endY)));
 const m=38,width=800,height=430,scale=Math.min((width-2*m)/(maxX-minX),(height-2*m)/(maxY-minY)),cx=(minX+maxX)/2,cy=(minY+maxY)/2;
 const x=(v:number)=>width/2+(v-cx)*scale,y=(v:number)=>height/2-(v-cy)*scale;
 const world=(event:React.PointerEvent)=>{const svg=ref.current!;const point=new DOMPoint(event.clientX,event.clientY).matrixTransform(svg.getScreenCTM()!.inverse());return{x:Math.round((cx+(point.x-width/2)/scale)*10)/10,y:Math.round((cy-(point.y-height/2)/scale)*10)/10}};
 const activePath=path.map(n=>physical.find(v=>v.name===n)).filter(Boolean) as Component[];
 const line=activePath.map(n=>`${x(n.x)},${y(n.y)}`).join(' ');
 return <div className="spatial"><div className="canvas-hint"><span>ENVIRONMENT 2D</span> · metres · drag to move · physical geometry independent of schematic</div><svg ref={ref} viewBox="0 0 800 430" role="img" aria-label="Physical network environment" onPointerMove={e=>{if(drag)setDrag({...drag,...world(e)})}} onPointerUp={e=>{if(drag){const p=world(e);onMove(drag.id,p.x,p.y);setDrag(null)}}} onPointerCancel={()=>setDrag(null)}>
 <defs><pattern id="grid" width={scale} height={scale} x={x(0)} y={y(0)} patternUnits="userSpaceOnUse"><path d={`M${scale} 0H0V${scale}`} fill="none" stroke={dark?'#31495c':'#d5dfe7'} strokeWidth="1"/></pattern></defs>
 <rect width={width} height={height} fill="url(#grid)"/><line x1={0} y1={y(0)} x2={width} y2={y(0)} stroke="#8a9ca8"/><line x1={x(0)} y1={0} x2={x(0)} y2={height} stroke="#8a9ca8"/>
 {Array.from({length:Math.min(25,Math.ceil(maxX)-Math.floor(minX)+1)},(_,i)=>Math.floor(minX)+i).map(v=><text key={v} x={x(v)} y={height-9} className="spatial-label" textAnchor="middle">{v}m</text>)}
 {Array.from({length:Math.min(25,Math.ceil(maxY)-Math.floor(minY)+1)},(_,i)=>Math.floor(minY)+i).map(v=><text key={v} x="6" y={y(v)+4} className="spatial-label">{v}m</text>)}
 {activePath.length>1&&<polyline points={line} fill="none" stroke="#16a89c" strokeWidth="3" strokeDasharray="8 5"/>}
 {physical.map(n=>{const px=x(drag?.id===n.id?drag.x:n.x),py=y(drag?.id===n.id?drag.y:n.y);return <g key={n.id} className="spatial-node" onPointerDown={e=>{e.stopPropagation();onSelect(n.id);const target=e.currentTarget;target.setPointerCapture(e.pointerId);setDrag({id:n.id,x:n.x,y:n.y})}}>
 {n.type==='wall'?<><line x1={px} y1={py} x2={x(Number(n.params.endX))} y2={y(Number(n.params.endY))} stroke={n.id===select?'#2c86ad':'#8494a0'} strokeWidth="7" strokeLinecap="round"/><circle cx={px} cy={py} r="5" fill="#8295a4"/></>:<><circle cx={px} cy={py} r="20" fill={nodeColor(n)} opacity=".12"/>{n.type==='ris'?<g transform={`translate(${px} ${py}) rotate(${-Number(n.params.normalAngle||0)})`}><rect x="-8" y="-15" width="16" height="30" rx="2" fill={nodeColor(n)}/><path d="M-6 -10H6 M-6 -4H6 M-6 2H6 M-6 8H6" stroke="#d4f0e9" strokeWidth="1"/><line x1="8" y1="0" x2="26" y2="0" stroke={nodeColor(n)} strokeWidth="1.5"/></g>:<circle cx={px} cy={py} r="10" fill={nodeColor(n)}/>}<circle cx={px} cy={py} r="17" fill="none" stroke={n.id===select?'#0ca2cf':'transparent'} strokeWidth="2"/></>}
 <text x={px} y={py-25} textAnchor="middle" className="spatial-node-label">{n.name}</text><text x={px} y={py+29} textAnchor="middle" className="spatial-label">{fmt(n.x,1)}, {fmt(n.y,1)} m</text>
 </g>})}
 <g transform="translate(675 387)"><path d={`M0 0H${scale}M0 -4V4M${scale} -4V4`} stroke="#8399aa"/><text x={scale/2} y="-8" textAnchor="middle" className="spatial-label">1 m</text></g>
 </svg><div className="scene-overlay">{activePath.length>1?'Dashed line: latest simulated route':'No active simulation route'} · coordinates in world frame</div></div>
}
function Workspace(){
 const [project,setProject]=useState<Project>(()=>preset('indoor'));const [projectEpoch,setProjectEpoch]=useState(0);const [selected,setSelected]=useState<string|null>('RIS1');const [history,setHistory]=useState<Project[]>([]);const [future,setFuture]=useState<Project[]>([]);
 const [tab,setTab]=useState<View>('Schematic');const [dock,setDock]=useState<Dock>('Terminal');const [dark,setDark]=useState(false);const [snap,setSnap]=useState(true);const [query,setQuery]=useState('');const [collapsed,setCollapsed]=useState<Record<string,boolean>>({});
 const [selection,setSelection]=useState(()=>getProject(project));const [result,setResult]=useState<Result|null>(null);const [beam,setBeam]=useState<Result|null>(null);const [phases,setPhases]=useState<any>(null);const [paths,setPaths]=useState<any[]>([]);const [instruments,setInstruments]=useState<Result|null>(null);const [waveform,setWaveform]=useState<Result|null>(null);const [cascade,setCascade]=useState<Result|null>(null);const [activePath,setActivePath]=useState<string[]>([]);const [diagnostics,setDiagnostics]=useState<string[]>([]);const [busy,setBusy]=useState(false);const [last,setLast]=useState('Ready');const [terminal,setTerminal]=useState(['WaveFlow Studio 2.1.0 · Python simulation console','Use help to list supported WaveFlow commands. Project edits are shared with the console.']);const [command,setCommand]=useState('');const [commandHistory,setCommandHistory]=useState<string[]>([]);const [commandIndex,setCommandIndex]=useState(-1);const [floating,setFloating]=useState<Dock|null>(null);const [floatingPos,setFloatingPos]=useState({x:110,y:120});const [bottomOpen,setBottomOpen]=useState(true);const [dockHeight,setDockHeight]=useState(230);
 const [newOpen,setNewOpen]=useState(false);
 const [libraryOpen,setLibraryOpen]=useState(false);const [reference,setReference]=useState<ReferenceTemplate|null>(null);const [referenceRun,setReferenceRun]=useState<Result|null>(null);const [validationReport,setValidationReport]=useState<ValidationReport|null>(null);
 const template=reference?.id===project.referenceTemplateId?reference:null;
 const mlActive=project.nodes.some(n=>['data-input','dataset-generator','ml-predictor','prediction-output'].includes(n.type));
 const generators=project.nodes.filter(n=>n.type==='dataset-generator');
 const mlData=isMLDataset(project.dataset)?project.dataset:undefined;
 const rawAttached=!!mlData&&!!rawCSIColumns(mlData.columns);
 const csiWorkflow=generators.some(n=>n.params.mode==='csi-time-series')||!!mlData&&(rawAttached||!!csiDatasetColumns(mlData.columns,true))||!!project.predictor_model?.csi_sequence;
 const [rawCSI,setRawCSI]=useState<{window:MLDataset;raw:MLDataset}|null>(null);
 const rawSnapshot=rawCSI?.window===mlData?rawCSI?.raw:undefined;
 const predictors=project.nodes.filter(n=>n.type==='ml-predictor');
 const hasBeamBridge=project.edges.some(e=>project.nodes.find(n=>n.id===e.source)?.type==='ml-predictor'&&project.nodes.find(n=>n.id===e.target)?.type==='controller'&&project.edges.some(f=>f.source===e.target&&project.nodes.find(n=>n.id===f.target)?.type==='ris'));
 const mlFileRef=useRef<HTMLInputElement>(null),mlJsonRef=useRef<HTMLInputElement>(null),modelFileRef=useRef<HTMLInputElement>(null);
 const fileRef=useRef<HTMLInputElement>(null);const datasetRef=useRef<HTMLInputElement>(null);const termRef=useRef<HTMLDivElement>(null);const snapshotRef=useRef(project);const requestRef=useRef(0);const selectedNode=project.nodes.find(n=>n.id===selected);const outputRef=useRef<HTMLDivElement>(null);
 useEffect(()=>{termRef.current?.scrollTo(0,termRef.current.scrollHeight)},[terminal,dock]);useEffect(()=>{snapshotRef.current=project},[project]);
 useEffect(()=>{const id=project.referenceTemplateId;if(!id){setReference(null);return}if(reference?.id===id)return;let alive=true;getReferenceTemplate(id).then(t=>alive&&setReference(t)).catch(e=>{if(alive){setReference(null);setDiagnostics(d=>['Reference unavailable: '+e.message,...d])}});return()=>{alive=false}},[project.referenceTemplateId,reference?.id]);
 const invalidate=()=>{requestRef.current++;setReferenceRun(null);setValidationReport(null);setResult(null);setBeam(null);setPhases(null);setPaths([]);setInstruments(null);setWaveform(null);setCascade(null);setActivePath([]);setLast('Project changed · rerun');};
 const message=(s:string)=>{setLast(s);setDiagnostics(d=>[s,...d].slice(0,40))};
 const commit=(p:Project,preserveResult=false)=>{setHistory(h=>[...h,{...project,selection}].slice(-60));setFuture([]);setProject(p);snapshotRef.current=p;if(!preserveResult)invalidate()};
 const replace=(p:Project)=>{setProjectEpoch(v=>v+1);commit(p);setSelection(getProject(p));setSelected(p.nodes.find(n=>n.type==='dataset-generator'&&['canvas','csi-time-series'].includes(String(n.params.mode)))?.id||p.nodes.find(n=>n.type==='ris')?.id||p.nodes[0]?.id||null);setTab('Schematic');message('Loaded '+p.name)};
 const undo=()=>{if(!history.length)return;const p=history[history.length-1];setFuture(f=>[{...project,selection},...f]);setHistory(h=>h.slice(0,-1));setProject(p);setSelection(getProject(p));setProjectEpoch(v=>v+1);invalidate();};
 const redo=()=>{if(!future.length)return;const p=future[0];setHistory(h=>[...h,{...project,selection}]);setFuture(f=>f.slice(1));setProject(p);setSelection(getProject(p));setProjectEpoch(v=>v+1);invalidate()};
 const patchNode=(key:string,value:string|number|boolean,asParam=false)=>{
 if(!selectedNode)return;const n=selectedNode;if(key==='name'&&!asParam){if(!String(value).trim()||project.nodes.some(x=>x.id!==n.id&&x.name===value)){message('Node name must be unique and non-empty.');return}}
 if(key==='name'){setSelection(s=>({ap:s.ap===n.name?String(value):s.ap,ris:s.ris===n.name?String(value):s.ris,ue:s.ue===n.name?String(value):s.ue}))}
 commit({...project,nodes:project.nodes.map(v=>v.id===n.id?asParam?{...v,params:{...v.params,[key]:value}}:{...v,[key]:value}:v)});
 };
 const patchSettings=(key:keyof Settings,value:string|number)=>commit({...project,settings:{...project.settings,[key]:value}});
 const addNode=(kind:Kind,dx:number=100+project.nodes.length%3*200,dy:number=55+Math.floor(project.nodes.length/3)*145,edge?:string)=>{
 const base:Record<Kind,string>={ap:'AP',ris:'RIS',ue:'UE',wall:'Wall',human:'Human','rf-source':'SRC',amp:'LNA',filter:'BPF',attenuator:'ATT','rf-receiver':'RX',lidar:'LID',camera:'CAM',radar:'RAD',features:'FEAT',ml:'ML',controller:'CTL','data-input':'DATA','dataset-generator':'GEN','ml-predictor':'PRED','prediction-output':'OUT'};
 let i=1;while(project.nodes.some(n=>n.name===base[kind]+i||n.id===base[kind]+i))i++;
 const n=createComponent(kind,base[kind]+i,2+i%7,3+i%5,dx,dy,kind==='ap'||kind==='ris'||kind==='rf-source'?{freqGHz:project.settings.frequencyGHz}:{});
 let p={...project,nodes:[...project.nodes,n],edges:[...project.edges]};
 if(edge){const old=p.edges.find(e=>e.id===edge);if(old){const domain=old.sourceHandle.split('-')[0],input=catalog(kind).ports.find(port=>port.dir==='in'&&port.domain===domain),output=catalog(kind).ports.find(port=>port.dir==='out'&&port.domain===domain);
 if(input&&output){
 const candidate={...p,edges:p.edges.filter(e=>e.id!==edge)};
 const a=makeLink(old.source,n.id,old.sourceHandle,input.id),b=makeLink(n.id,old.target,output.id,old.targetHandle);
 if(validConnection(candidate,a)&&validConnection({...candidate,edges:[...candidate.edges,a]},b)){const src=candidate.nodes.find(v=>v.id===old.source)!,dst=candidate.nodes.find(v=>v.id===old.target)!;
 if(Math.abs(dst.dy-src.dy)<65&&dst.dx>src.dx){const placement=src.dx+205,shift=Math.max(0,placement+205-dst.dx);p={...candidate,nodes:candidate.nodes.map(v=>v.id===n.id?{...v,dx:placement,dy:src.dy}:v.dx>=dst.dx-1?{...v,dx:v.dx+shift}:v),edges:[...candidate.edges,a,b]}}
 else {p={...candidate,nodes:candidate.nodes.map(v=>v.id===n.id?{...v,dx:(src.dx+dst.dx)/2,dy:Math.max(src.dy,dst.dy)+145}:v),edges:[...candidate.edges,a,b]}}
 message('Inserted '+n.name+' into selected wire.')}else message('Cannot splice here; placed unconnected.')}
 else message('Port domains do not match; placed unconnected.');}}
 commit(p);setSelected(n.id);if(kind==='ap'||kind==='ris'||kind==='ue'){setSelection(s=>({...s,[kind]:s[kind]||n.name}))}
 };
 const remove=()=>{if(!selectedNode)return;commit({...project,nodes:project.nodes.filter(n=>n.id!==selectedNode.id),edges:project.edges.filter(e=>e.source!==selectedNode.id&&e.target!==selectedNode.id)});setSelected(null)};
 const download=()=>{const body=JSON.stringify({...project,selection},null,2);if(new Blob([body]).size>8e6){message('Project exceeds 8 MB export limit. Reduce the dataset or remove the attached model.');return}saveFile(project.name.replace(/[^a-zA-Z0-9_-]+/g,'-')+'.waveflow.json',body);message('Project exported')};
 const upload=async(file?:File)=>{if(!file)return;try{if(file.size>8e6)throw Error('Project larger than 8 MB.');replace(parseProject(JSON.parse(await file.text())))}catch(e){message('Import error: '+(e as Error).message)}finally{if(fileRef.current)fileRef.current.value=''}};
 const uploadDataset=async(file?:File)=>{if(!file||!template?.dataset_schema)return;try{
 if(file.size>7.5e6)throw Error('Dataset file exceeds 7.5 MB; convert a bounded subset.');
 const parsed=JSON.parse(await file.text());if(!parsed||typeof parsed!=='object'||Array.isArray(parsed)||parsed.schema!==template.dataset_schema)throw Error('Expected '+template.dataset_schema+' JSON.');
 const p={...project,dataset:parsed};if(new Blob([JSON.stringify(p)]).size>7.9e6)throw Error('Project and dataset exceed transport limit.');
 commit(p);setTab('Research results');message('Dataset attached · '+file.name);
 }catch(e){message('Dataset import error: '+(e as Error).message)}finally{if(datasetRef.current)datasetRef.current.value=''}};
 const mlPayloadFits=(p:Project)=>{if(new Blob([JSON.stringify({...p,selection},null,2)]).size>7.9e6)throw Error('Project exceeds the 8 MB transport/export budget; use a smaller dataset or model.')};
 const uploadMLCSV=async(file?:File)=>{if(!file)return;const revision=requestRef.current;try{
  if(file.size>4e6)throw Error('CSV exceeds 4 MB; prepare a bounded subset.');
  const dataset=parseMLCSV(await file.text());if(requestRef.current!==revision)throw Error('Project changed during file import. Reopen the file.');
  const p={...project,dataset};mlPayloadFits(p);commit(p);if(rawCSIColumns(dataset.columns)||csiDatasetColumns(dataset.columns,true)){setTab('Dataset');setBottomOpen(false)}message('CSV attached · '+file.name+' · '+dataset.rows.length+' rows');
 }catch(e){message('CSV import error: '+(e as Error).message);setDock('Diagnostics');setBottomOpen(true)}finally{if(mlFileRef.current)mlFileRef.current.value=''}};
 const uploadMLJSON=async(file?:File)=>{if(!file)return;const revision=requestRef.current;try{
  if(file.size>7.5e6)throw Error('Dataset JSON exceeds 7.5 MB; prepare a bounded subset.');
  const dataset=parseMLDataset(JSON.parse(await file.text()));if(requestRef.current!==revision)throw Error('Project changed during file import. Reopen the file.');
  const p={...project,dataset};mlPayloadFits(p);commit(p);setTab('Dataset');message('Dataset JSON attached · '+dataset.rows.length+' rows');
 }catch(e){message('Dataset JSON import error: '+(e as Error).message);setDock('Diagnostics');setBottomOpen(true)}finally{if(mlJsonRef.current)mlJsonRef.current.value=''}};
 const configureGeneratedPredictor=()=>{
  if(predictors.length!==1||project.predictor_model||!mlData)return;
  const config=suggestedDatasetConfig(mlData);
  if(!config){message('Expected compatible RF or windowed CSI dataset columns.');return}
  if(project.nodes.some(n=>n.type==='controller')){message(config.canvas||config.csi?'Configure these suggested targets with a standalone predictor (no absolute-azimuth beam controller).':'A local deflection label cannot be configured as an absolute-azimuth beam command.');return}
  const nodes=project.nodes.map(n=>n.id===predictors[0].id?{...n,params:{...n.params,task:config.task,algorithm:config.task==='regression'&&n.params.algorithm==='logistic'?'ridge':config.task==='classification'&&n.params.algorithm==='ridge'?'decision-tree':n.params.algorithm,features:config.features.join(','),targets:(config.targets??[config.target]).join(','),groupColumn:'',splitMode:'auto'}}:n);
  commit({...project,nodes});message('Predictor configured for '+(config.targets??[config.target]).join(', ')+' · '+config.task+(config.csi?' · causal windows and trajectory-aware holdout':' · confirm features are independently available.'));
 };
 const attachPredictorModel=(value:unknown,preserveResult=false)=>{try{
  const model=parsePredictorArtifact(value);
  if(predictors.length!==1)throw Error('Attach one model to a project with exactly one ML Predictor.');
  if(model.csi_sequence&&hasBeamBridge)throw Error('A complex CSI forecasting model cannot drive the predicted-azimuth bridge. Use Prediction output or a CSI policy reference.');
  // Intentional synchronization on explicit import/attach; the backend checks equality with the frozen model.
  const featureSource=project.edges.find(e=>e.target===predictors[0].id&&e.targetHandle==='ml-in')?.source;
  const nodes=project.nodes.map(n=>n.id===predictors[0].id?{...n,params:{...n.params,algorithm:model.algorithm,task:model.task,features:model.features.join(','),targets:model.targets.join(',')}}:n.id===featureSource&&n.type==='features'?{...n,params:{...n.params,method:model.preprocessing.method}}:n);
  const p={...project,nodes,predictor_model:model};mlPayloadFits(p);commit(p,preserveResult);message('Frozen model attached · '+model.algorithm+' · predictor settings synchronized');
 }catch(e){message('Model attachment error: '+(e as Error).message);setDock('Diagnostics');setBottomOpen(true)}};
 const uploadPredictorModel=async(file?:File)=>{if(!file)return;const revision=requestRef.current;try{
  if(file.size>4e6)throw Error('Model file exceeds 4 MB.');
  const model=JSON.parse(await file.text());if(requestRef.current!==revision)throw Error('Project changed during model import. Reopen the file.');
  attachPredictorModel(model);
 }catch(e){message('Model import error: '+(e as Error).message);setDock('Diagnostics');setBottomOpen(true)}finally{if(modelFileRef.current)modelFileRef.current.value=''}};
 const removePredictorModel=()=>{const {predictor_model,...p}=project;commit(p);message('Frozen model removed; prediction requires an attached model.')};
 const downloadPredictorModel=()=>{if(project.predictor_model)saveFile('waveflow-'+project.predictor_model.algorithm+'-model.json',JSON.stringify(project.predictor_model,null,2))};
 const removeDataset=()=>{const {dataset,...p}=project;commit(p);message('Dataset removed from editable project');};
 const loadReference=(t:ReferenceTemplate)=>{try{const p=parseProject({...t.project,referenceTemplateId:t.id});replace(p);setReference(t);setLibraryOpen(false);message('Loaded editable reference copy · '+t.title)}catch(e){message('Template load error: '+(e as Error).message)}};
 const setOutput=(a:string,b:Result)=>{
 const r=b.result??{};if(RESEARCH_ACTIONS.includes(a)){setReferenceRun(b);setResult(a==='ml-beam-evaluate'?{...r,pwr_dBm:r.predicted_power_dBm,snr_dB:r.predicted_snr_dB,beam_angle:r.native_applied_angle_deg}:r);setPhases(b.phases??null);if(['single-beam','phase-compare','multi-select','ml-beam-evaluate'].includes(a)&&b.selection?.ap&&b.selection?.ris&&b.selection?.ue)setActivePath([b.selection.ap,b.selection.ris,b.selection.ue]);else setActivePath([]);setTab('Research results');setBottomOpen(false)}
 if(a==='connect'||a==='direct'){setResult(r);setPhases(b.phases??null);const s=b.selection??selection;setActivePath(a==='direct'?[s.ap,s.ue]:[s.ap,s.ris,s.ue]);setDock('Metrics')}
 if(a==='sweep'){setBeam({...r,trace:b.trace??r.trace??[]});setDock('Beam sweep')}
 if(a==='paths'){const p=b.paths??r.paths??[];setPaths(p);if(p.length)setActivePath(p[0].path??[]);setDock('Paths')}
 if(a==='waveform'){setWaveform(r);setInstruments(b.instruments??null);setDock('Waveform')}
 if(a==='cascade'){setCascade(r);setDock('RF cascade')}
 if(a==='validate'){setDiagnostics(d=>[JSON.stringify(r,null,2),...d]);setDock('Diagnostics')}
 if(b.warnings)for(const w of b.warnings)message(typeof w==='string'?w:JSON.stringify(w));
 };
 const api=async(a:string,cmd?:string,research=false)=>{
 if(busy)return;const revision=requestRef.current;setBusy(true);setLast(cmd?'Running command…':'Running '+a+'…');
 const requested=cmd?cmd.trim().split(/\s+/)[0].toLowerCase():a;
 const payload={...project,selection,action:a,...(cmd?{command:cmd}:{})};
 if(!isMLAction(requested)&&!['deepsense','zakeri-kd','jrdb-human','csi-window'].includes(requested))delete payload.dataset;
 if(!isMLAction(requested))delete payload.predictor_model;
 if(isMLAction(requested)&&requested==='ml-train')delete payload.predictor_model;
 if(!cmd)setTerminal(t=>[...t,`waveflow> ${a}  # GUI · ${project.settings.engine}`]);
 try{const resp=await fetch(appUrl('/studio/api/'+(cmd?'cli':'run')),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});const body=await resp.json();if(!resp.ok||body.error)throw Error(body.error||`HTTP ${resp.status}`);
 if(revision!==requestRef.current){setTerminal(t=>[...t,'Result ignored: project changed while request was running.']);return}
 const used=body.action??a;
 if(used==='dataset-generate'||used==='csi-window'){
  const dataset=parseMLDataset(body.dataset);
  if(used==='dataset-generate'&&!['generated-rf','generated-csi'].includes(String(dataset.source_kind)))throw Error('Generator returned an unexpected dataset provenance.');
  if(used==='csi-window'&&!csiDatasetColumns(dataset.columns))throw Error('Preprocessing returned an unexpected CSI window schema.');
  const raw=body.raw_dataset?parseMLDataset(body.raw_dataset):used==='csi-window'&&rawAttached?mlData:undefined;
  const updated={...project,dataset};mlPayloadFits(updated);commit(updated);setRawCSI(raw?{window:dataset,raw}:null);
  setTab('Dataset');setBottomOpen(!!cmd);if(cmd)setDock('Terminal');
  const details=body.result??{};setTerminal(t=>[...t,body.output??JSON.stringify(details,null,2).slice(0,3500),`Attached ${dataset.rows.length} rows × ${dataset.columns.length} columns · ready for ML`]);
  const genWarnings=Array.isArray(body.warnings)?body.warnings.filter((v:unknown)=>typeof v==='string'):[];
  if(genWarnings.length)setDiagnostics(d=>[...genWarnings,...d].slice(0,40));
  setLast('Completed · '+used+' · dataset attached');return;
 }
 if(body.result)setOutput(used,body);
 if(research||RESEARCH_ACTIONS.includes(used)){setReferenceRun(body);setValidationReport(null);setTab('Research results');}
 setTerminal(t=>[...t,body.output??`${used} completed. ${JSON.stringify(body.result??{},null,2).slice(0,3500)}`]);setLast('Completed · '+used);if(cmd)setDock('Terminal');setBottomOpen(!(research||RESEARCH_ACTIONS.includes(used)))
 }catch(err){const m=(err as Error).message;setTerminal(t=>[...t,'Error: '+m]);message(m);if(cmd)setDock('Terminal');else {setDock('Diagnostics');setBottomOpen(true)}}finally{setBusy(false)}
 };
 const run=(a:string)=>api(a);
 const runReference=()=>{if(template)api(template.action,undefined,true)};
 const validateReference=async()=>{
 if(!template||busy)return;const revision=requestRef.current;setBusy(true);setValidationReport(null);setLast('Validating '+template.title+'…');
 setTerminal(t=>[...t,'waveflow> validate reference '+template.id+' # GUI']);
 try{
 const response=await fetch(appUrl('/studio/api/templates/validate'),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({template_id:template.id,project:{...project,selection}})});
 const body=await response.json();if(!response.ok||body.error||!Array.isArray(body.checks)||typeof body.passed!=='boolean')throw Error(body.error||'Invalid validation response');
 if(revision!==requestRef.current){setTerminal(t=>[...t,'Validation ignored: project changed while request was running.']);return}
 if(body.run?.result)setOutput(body.run.action??template.action,body.run);
 setReferenceRun(body.run??null);setValidationReport(body);setTab('Research results');setBottomOpen(false);
 setLast(validationLabel(body)+' · '+template.title+(body.modified?' · edited copy':''));
 setTerminal(t=>[...t,JSON.stringify({template_id:body.template_id,modified:body.modified,passed:body.passed,checks:body.checks},null,2)])
 }catch(e){const msg=(e as Error).message;message(msg);setTerminal(t=>[...t,'Validation error: '+msg]);setDock('Diagnostics');setBottomOpen(true)}finally{setBusy(false)}
 };
 const submitCLI=()=>{const value=command.trim();if(!value||busy)return;setCommand('');setCommandHistory(h=>[...h,value]);setCommandIndex(-1);setTerminal(t=>[...t,'waveflow> '+value]);if(value==='clear'){setTerminal(['Terminal cleared.']);return}api('cli',value)};
 useEffect(()=>{const listener=(e:KeyboardEvent)=>{if(e.ctrlKey||e.metaKey){if(e.key.toLowerCase()==='s'){e.preventDefault();download()}else if(e.key.toLowerCase()==='z'&&!(e.target instanceof HTMLInputElement)){e.preventDefault();e.shiftKey?redo():undo()}else if(e.key.toLowerCase()==='y'){e.preventDefault();redo()}}};window.addEventListener('keydown',listener);return()=>window.removeEventListener('keydown',listener)});
 const inspectorInput=(label:string,key:string,value:any,asParam=false)=>{const id=`prop-${key}`;return <label className="field" htmlFor={id} key={key}><span>{label}</span>{typeof value==='number'?<input id={id} type="number" step="any" key={selectedNode?.id+'-'+key+'-'+value} defaultValue={value} onBlur={e=>{if(e.target.value.trim()&&Number.isFinite(Number(e.target.value))&&Number(e.target.value)!==value)patchNode(key,Number(e.target.value),asParam)}} onKeyDown={e=>{if(e.key==='Enter')e.currentTarget.blur()}}/>:<input id={id} key={selectedNode?.id+'-'+key+'-'+value} defaultValue={String(value??'')} onBlur={e=>{if(e.target.value!==value)patchNode(key,e.target.value,asParam)}} onKeyDown={e=>{if(e.key==='Enter')e.currentTarget.blur()}}/>}</label>};
 const mlParamControl=(key:string,value:any)=>{
  let options:readonly string[]|undefined;
  const label:Record<string,string>={algorithm:'Algorithm',task:'Prediction task',features:'Feature columns',targets:'Target columns',groupColumn:'Group column (optional)',splitMode:'CSI holdout strategy',history:'History frames',horizon:'Forecast horizon (frames)',testFraction:'Held-out fraction',seed:'Random seed',method:'Preprocessing method',policy:'Controller policy',predictionRow:'Prediction row (0-based)',target:'Azimuth target (optional)'};
  if(selectedNode?.type==='ml-predictor'&&key==='algorithm')options=ML_ALGORITHMS;
  if(selectedNode?.type==='ml-predictor'&&key==='task')options=['classification','regression'];
  if(selectedNode?.type==='ml-predictor'&&key==='splitMode'){
   if(!csiWorkflow&&value==='auto')return null;
   options=['auto','group','chronological'];
  }
  if(selectedNode?.type==='features'&&['history','horizon'].includes(key)&&!csiWorkflow)return null;
  if(selectedNode?.type==='features'&&key==='method'&&mlActive)options=['standardize','minmax','none',...(value==='custom'?['custom']:[])];
  if(selectedNode?.type==='controller'&&key==='policy'&&mlActive)options=['adaptive','predicted-azimuth',...(value!=='adaptive'&&value!=='predicted-azimuth'?[String(value)]:[])];
  if(!options)return inspectorInput(label[key]??key,key,value,true);
  const id='prop-'+key;
  return <label className="field" htmlFor={id} key={key}><span>{label[key]??key}</span><select id={id} value={String(value)} onChange={e=>{
   const v=e.target.value;
   if(key==='task'&&selectedNode&&(v==='regression'&&selectedNode.params.algorithm==='logistic'||v==='classification'&&selectedNode.params.algorithm==='ridge')){
    commit({...project,nodes:project.nodes.map(n=>n.id===selectedNode.id?{...n,params:{...n.params,task:v,algorithm:'decision-tree'}}:n)});return
   }
   patchNode(key,v,true)
  }}>{options.map(o=><option key={o} value={o} disabled={key==='algorithm'&&(o==='logistic'&&selectedNode?.params.task==='regression'||o==='ridge'&&selectedNode?.params.task==='classification')}>{key==='splitMode'?(o==='auto'?'Auto · safe holdout':o==='group'?'Disjoint trajectories':'Chronological · purged'):o}</option>)}</select></label>
 };
 const generatorParamControl=(key:string,value:string|number|boolean)=>{
  const label:Record<string,string>={mode:'Builder mode',samples:'Samples',seed:'Random seed',maxDeflection:'Max deflection (°)',distanceMin:'Min distance (m)',distanceMax:'Max distance (m)',xMin:'X minimum (m)',xMax:'X maximum (m)',yMin:'Y minimum (m)',yMax:'Y maximum (m)',zMin:'Z minimum (m)',zMax:'Z maximum (m)',binsX:'X bins',binsY:'Y bins',binsZ:'Z bins',txPower:'TX power (dBm)',apGain:'AP gain (dBi)',ueGain:'UE gain (dBi)',bandwidthMHz:'Bandwidth (MHz)',noiseFigure:'Noise figure (dB)',frequencyGHz:'Frequency (GHz)',risElements:'RIS elements per side',phaseBits:'Phase bits',scanStep:'Azimuth scan step (°)',scenario:'SimRIS scenario',apX:'Fixed AP X (m)',apY:'Fixed AP Y (m)',apZ:'Fixed AP Z (m)',risX:'Fixed RIS X (m)',risY:'Fixed RIS Y (m)',risZ:'Fixed RIS Z (m)',
    panelMode:'RIS paths',targetSource:'Position reference',humanName:'Human marker',sampling:'Position sampling',
    offsetXMin:'X offset min (m)',offsetXMax:'X offset max (m)',offsetYMin:'Y offset min (m)',offsetYMax:'Y offset max (m)',offsetZMin:'Z offset min (m)',offsetZMax:'Z offset max (m)',
    powerMode:'Transmit power',txPowerMin:'Power start (dBm)',txPowerMax:'Power end (dBm)',frequencyMode:'Frequency',frequencyMin:'Frequency start (GHz)',frequencyMax:'Frequency end (GHz)',
    wallMotion:'Wall positions',wallOffsetXMin:'Wall X offset min (m)',wallOffsetXMax:'Wall X offset max (m)',wallOffsetYMin:'Wall Y offset min (m)',wallOffsetYMax:'Wall Y offset max (m)',
    profile:'CSI channel profile',trajectoryCount:'Trajectories',dtMs:'Frame interval (ms)',speedMps:'Speed (m/s)',headingDeg:'Heading (°)',
    positionJitterM:'Start jitter (m)',headingJitterDeg:'Heading jitter (°)',history:'History frames',horizon:'Forecast horizon (frames)',
    channelModel:'Temporal channel',kFactorDb:'Rician K (dB)',groupCount:'Element groups',includeDirect:'Direct path',sensorMode:'Sensing input'};
  const params={...catalog('dataset-generator').params,...selectedNode?.params},mode=params.mode;
  if(mode==='csi-time-series'&&key==='samples')label.samples='Frames per trajectory';
  const selects:Record<string,[string,string][]>={
   mode:DATASET_MODES.map(o=>[o,o==='canvas'?'Canvas scenario':o==='csi-time-series'?'CSI time series':o==='static'?'static · fixed AP/RIS':o==='simris'?'SimRIS · scanned oracle':o]),scenario:[['1','1'],['2','2']],
   panelMode:[['selected','Selected RIS'],['parallel','Parallel RIS paths']],targetSource:[['ue','UE position'],['human','Human marker']],
   sampling:[['random','Random'],['grid','Grid'],['trajectory','Trajectory'],['fixed','Fixed position']],
   humanName:[['','Auto (one human)'],...project.nodes.filter(n=>n.type==='human').map(n=>[n.id,n.name] as [string,string])],
   powerMode:[['fixed','Canvas value'],['sweep','Linear sweep']],frequencyMode:[['fixed','Canvas value'],['sweep','Linear sweep']],
   wallMotion:[['fixed','Canvas positions'],['translate','Translate walls']],
   profile:[['effective','Effective CSI · fixed probe'],['groups','Grouped RIS contributions']],
   channelModel:[['rician','LOS + correlated Rician'],['los','Geometric LOS']],
   includeDirect:[['true','Included'],['false','Excluded']],sensorMode:[['none','CSI only'],['lidar','Synthetic LiDAR centroid']]
  };
  const canvasKeys=['panelMode','targetSource','humanName','sampling','offsetXMin','offsetXMax','offsetYMin','offsetYMax','offsetZMin','offsetZMax','powerMode','txPowerMin','txPowerMax','frequencyMode','frequencyMin','frequencyMax','wallMotion','wallOffsetXMin','wallOffsetXMax','wallOffsetYMin','wallOffsetYMax'];
  const csiKeys=['profile','trajectoryCount','dtMs','speedMps','headingDeg','positionJitterM','headingJitterDeg','history','horizon','channelModel','kFactorDb','groupCount','includeDirect','sensorMode'];
  if(mode==='csi-time-series'){
   if(!['mode','samples','seed','panelMode','targetSource','humanName',...csiKeys].includes(key))return null;
   if(key==='humanName'&&params.targetSource!=='human'||key==='kFactorDb'&&params.channelModel!=='rician'||['groupCount','includeDirect'].includes(key)&&params.profile!=='groups'||key==='panelMode'&&params.profile==='groups')return null;
  }else if(csiKeys.includes(key))return null;
  else if(mode==='canvas'){
   if(!['mode','samples','seed',...canvasKeys].includes(key))return null;
   if(key==='humanName'&&params.targetSource!=='human'||key.startsWith('offset')&&params.sampling==='fixed'||['txPowerMin','txPowerMax'].includes(key)&&params.powerMode!=='sweep'||['frequencyMin','frequencyMax'].includes(key)&&params.frequencyMode!=='sweep'||key.startsWith('wallOffset')&&params.wallMotion!=='translate')return null;
  }else{
   if(canvasKeys.includes(key))return null;
   const fixed=['apX','apY','apZ','risX','risY','risZ'],bins=['binsX','binsY','binsZ'],distance=['distanceMin','distanceMax'],simris=['scanStep','scenario'],budget=['txPower','apGain','ueGain','bandwidthMHz','noiseFigure','phaseBits'];
   if(fixed.includes(key)&&mode!=='static'||bins.includes(key)&&mode!=='stratified'||distance.includes(key)&&mode!=='ris-aware'||simris.includes(key)&&mode!=='simris'||budget.includes(key)&&mode==='simris')return null;
  }
  if(selects[key]){
   let options=selects[key];
   // Older projects may store the human's name rather than ID.
   if(key==='humanName'&&!options.some(([v])=>v===String(value)))options=[...options,[String(value),String(value)]];
   return <label className="field" htmlFor={'prop-'+key} key={key}><span>{label[key]}</span><select id={'prop-'+key} value={String(value)} onChange={e=>{
    const v=e.target.value;
    if(selectedNode&&key==='mode'&&v==='csi-time-series'){commit({...project,nodes:project.nodes.map(n=>n.id===selectedNode.id?{...n,params:{...n.params,mode:v,powerMode:'fixed',frequencyMode:'fixed',wallMotion:'fixed',samples:Math.min(200,Math.max(8,Number(n.params.samples)||64)),...(n.params.profile==='groups'?{panelMode:'selected'}:{})}}:n)});return}
    if(selectedNode&&key==='profile'&&v==='groups'){commit({...project,nodes:project.nodes.map(n=>n.id===selectedNode.id?{...n,params:{...n.params,profile:v,panelMode:'selected'}}:n)});return}
    patchNode(key,key==='scenario'?Number(v):key==='includeDirect'?v==='true':v,true)
   }}>{options.map(([v,l])=><option key={v} value={v}>{l}</option>)}</select></label>;
  }
  return inspectorInput(label[key]??key,key,value,true);
 };
 const csiGenerator=selectedNode?.type==='dataset-generator'&&selectedNode.params.mode==='csi-time-series';
 const canvasGenerator=selectedNode?.type==='dataset-generator'&&['canvas','csi-time-series'].includes(String(selectedNode.params.mode));
 const canvasPanelNames=()=>{
  const ap=project.nodes.find(n=>n.type==='ap'&&n.name===selection.ap),ue=project.nodes.find(n=>n.type==='ue'&&n.name===selection.ue);
  const wire=(source:string,target:string)=>project.edges.some(e=>e.source===source&&e.target===target&&e.sourceHandle==='rf-out'&&e.targetHandle==='rf-in');
  if(!ap||!ue)return [];
  return project.nodes.filter(n=>n.type==='ris'&&(selectedNode?.params.panelMode==='parallel'&&selectedNode?.params.profile!=='groups'||n.name===selection.ris)&&wire(ap.id,n.id)&&wire(n.id,ue.id)).map(n=>n.name);
 };

 const controlSelect=(type:'ap'|'ris'|'ue')=><label className="field"><span>{type.toUpperCase()}</span><select value={project.nodes.some(n=>n.type===type&&n.name===selection[type])?selection[type]:''} onChange={e=>{setSelection(s=>({...s,[type]:e.target.value}));invalidate()}}><option value="">Select {type.toUpperCase()}</option>{project.nodes.filter(n=>n.type===type).map(n=><option key={n.id}>{n.name}</option>)}</select></label>;
 const infoRows=(r:Result|null)=>r?Object.entries(r).filter(([,v])=>typeof v==='string'||typeof v==='number'||typeof v==='boolean').map(([k,v])=><div className="result-field" key={k}><span>{k.replaceAll('_',' ')}</span><b>{fmt(v)}</b></div>):<div className="empty-state">No result yet. Choose a simulation operation.</div>;
 const renderDock=(which:Dock,inFloat=false):React.ReactNode=>{
 if(which==='Terminal')return <div className="terminal"><div ref={!inFloat?termRef:undefined} className="terminal-output" aria-live="polite">{terminal.map((l,i)=><pre key={i} className={l.startsWith('waveflow>')?'terminal-command':l.startsWith('Error:')?'terminal-error':''}>{l}</pre>)}</div><form className="terminal-input" onSubmit={e=>{e.preventDefault();submitCLI()}}><span>waveflow&gt;</span><input aria-label="WaveFlow CLI command" value={command} onChange={e=>setCommand(e.target.value)} placeholder="help, connect AP1 RIS1 UE1, sweep, paths…" onKeyDown={e=>{if(e.key==='ArrowUp'){e.preventDefault();const prev=commandIndex<0?commandHistory.length-1:Math.max(0,commandIndex-1);if(commandHistory[prev]){setCommandIndex(prev);setCommand(commandHistory[prev])}}if(e.key==='ArrowDown'){e.preventDefault();const n=commandIndex+1;if(n>=commandHistory.length){setCommandIndex(-1);setCommand('')}else{setCommandIndex(n);setCommand(commandHistory[n]||'')}}}}/><button disabled={busy} type="submit"><Play size={12}/> Run</button><button type="button" onClick={()=>setTerminal(['Terminal cleared.'])}>Clear</button></form></div>;
 if(which==='Metrics')return <div className="metrics-grid">{infoRows(result)}</div>;
 if(which==='Phase matrix')return <PhaseGrid phases={phases}/>;
 if(which==='Beam sweep')return <div className="dock-split"><Plot data={asPoints(beam?.trace).sort((a,b)=>a.x-b.x)} title="Measured beam sweep" xLabel="Angle (°)" yLabel="SNR (dB)"/><div className="metrics-grid slim">{infoRows(beam)}</div></div>;
 if(which==='Waveform')return <div className="dock-split"><Plot data={asPoints(instruments?.time?.map((v:any)=>({x:v.t_us,y:v.i})))} title="OFDM TX · in-phase" xLabel="Time (µs)" yLabel="Amplitude"/><div className="metrics-grid slim">{infoRows(waveform)}</div></div>;
 if(which==='Spectrum')return <Plot data={asPoints(instruments?.spectrum)} title="OFDM TX spectrum" xLabel="Baseband frequency (MHz)" yLabel="dB relative to peak"/>;
 if(which==='Constellation')return <Plot data={asPoints(instruments?.constellation?.map((v:any)=>({x:v.i,y:v.q})))} title="OFDM TX constellation" xLabel="I" yLabel="Q" scatter/>;
 if(which==='Paths')return <DataTable rows={paths}/>;
 if(which==='RF cascade')return <div className="dock-split"><Plot data={asPoints(cascade?.stages?.map((s:any,i:number)=>({x:i+1,y:s.cumulative_gain_dB})))} title="RF cascade · cumulative gain" xLabel="Stage" yLabel="Gain (dB)"/><div className="table-area"><DataTable rows={cascade?.stages??[]}/></div></div>;
 return <div className="diagnostics"><b>Design diagnostics</b><p>Connections are validated for matching port domains, direction, duplicate links and RF cycles. Generic ML executes a bounded typed imported or generated dataset → preprocessing → predictor pipeline, optionally evaluating a predicted azimuth through a connected beam controller and RIS. Reference sensing blocks retain their experiment-specific runtime. Camera remains design-only; ideal radar runs in SiGMA. Other arbitrary graphs are not executable.</p>{diagnostics.length?diagnostics.map((d,i)=><pre key={i}>{d}</pre>):<p>No errors recorded. Run Validate for backend validation.</p>}<button onClick={()=>run('validate')}>Validate project</button></div>
 };
 return <div className="studio" data-theme={dark?'dark':'light'} data-busy={busy}>
 <header className="topbar"><div className="brand"><span className="brand-icon"><Activity size={24}/></span><div><strong>WaveFlow <span>Studio</span></strong><small>RF, SENSING & WIRELESS INTELLIGENCE</small></div></div><div className="project-title"><span>PROJECT /</span><b>{project.name}</b><span className="version">v2.1</span></div><div className="top-right"><span className="engine-indicator"><i/>{busy?'Executing':'Python engine'}</span><button title={dark?'Light theme':'Dark theme'} onClick={()=>setDark(!dark)}>{dark?<Sun size={19}/>:<Moon size={19}/>}</button><a href={classicUrl} title="Legacy web interface">Classic ↗</a></div></header>
 <nav className="menubar"><button onClick={()=>setNewOpen(true)}>New</button><button onClick={()=>fileRef.current?.click()}>Open</button><button onClick={download}>Save project</button><button className="reference-menu-button" onClick={()=>setLibraryOpen(true)}><BookOpen size={13}/> Reference templates</button><span className="line"/><button onClick={undo} disabled={!history.length}>Undo</button><button onClick={redo} disabled={!future.length}>Redo</button><span className="line"/><button onClick={()=>{setDock('Diagnostics');setBottomOpen(true)}}>Diagnostics</button><button onClick={()=>{setDock('Terminal');setBottomOpen(true)}}>Terminal</button><span className="menubar-right">Workspace / Engineering design</span><input type="file" accept=".json,application/json" hidden ref={fileRef} onChange={e=>upload(e.target.files?.[0])}/></nav>
 <div className="ribbon">
  <div className="ribbon-group"><button title="New project" onClick={()=>setNewOpen(true)}><File size={18}/><small>New</small></button><button title="Open project" onClick={()=>fileRef.current?.click()}><FolderOpen size={18}/><small>Open</small></button><button title="Save project" onClick={download}><Download size={18}/><small>Export</small></button><select aria-label="Reference preset" value="" onChange={e=>{if(e.target.value)replace(preset(e.target.value))}}><option value="">Reference presets</option><option value="indoor">Indoor RIS</option><option value="multi">Multi-RIS corridor</option><option value="direct">Direct link</option><option value="cascade">RF receive cascade</option><option value="canvas-dataset">Canvas Dataset + ML</option><option value="csi-dataset">CSI Dataset + ML</option><option value="dataset-generator">Dataset Generator + ML</option><option value="ml-predictor">ML Predictor workflow</option><option value="ml-beam">ML beam regression workflow</option></select></div>
  <div className="ribbon-group"><button disabled={!history.length} title="Undo" onClick={undo}><Undo2 size={17}/><small>Undo</small></button><button disabled={!future.length} title="Redo" onClick={redo}><Redo2 size={17}/><small>Redo</small></button><button disabled={!selectedNode} title="Delete component" onClick={remove}><Trash2 size={17}/><small>Delete</small></button><button className={snap?'active':''} title="Toggle grid snap" onClick={()=>setSnap(!snap)}><Grid2X2 size={17}/><small>Snap</small></button></div>
  <div className="ribbon-group simulation-ribbon"><button className="primary" disabled={busy} onClick={()=>run('connect')}><Play size={17} fill="currentColor"/><small>Connect</small></button><button disabled={busy} onClick={()=>run('sweep')}><Activity size={17}/><small>Sweep</small></button><button disabled={busy} onClick={()=>run('paths')}><Layers size={17}/><small>Paths</small></button><button disabled={busy} onClick={()=>run('waveform')}><Activity size={17}/><small>OFDM</small></button><button disabled={busy} onClick={()=>run('cascade')}><Radio size={17}/><small>Cascade</small></button><button disabled={busy} onClick={()=>run('direct')}><Wifi size={17}/><small>Direct</small></button></div>
  <div className="ribbon-kpis"><div><small>RECEIVED POWER</small><b>{fmt(result?.pwr_dBm??cascade?.pwr_dBm)} <sub>dBm</sub></b></div><div><small>SNR</small><b>{fmt(result?.snr_dB??beam?.best_snr_dB)} <sub>dB</sub></b></div><div><small>BEAM</small><b>{fmt(result?.beam_angle??beam?.best_angle_deg,1)} <sub>°</sub></b></div></div>
 </div>
 {template&&<div className="reference-context"><div><BookOpen size={16}/><span><b>{template.title}</b><small>Editable reference copy · {actionLabel(template.action)}</small></span></div><span className={'reference-badge '+validationClass(validationReport)}>{validationLabel(validationReport)}</span>{template.dataset_schema&&<><input ref={datasetRef} hidden type="file" accept=".json,application/json" aria-label="Dataset JSON file" onChange={e=>uploadDataset(e.target.files?.[0])}/><button className="research-button" disabled={busy} onClick={()=>datasetRef.current?.click()}><FolderOpen size={14}/> {project.dataset?'Replace dataset':'Import dataset'}</button>{project.dataset&&<button className="research-button" disabled={busy} onClick={removeDataset} title="Remove attached dataset"><Trash2 size={14}/></button>}</>}<button className="research-button" disabled={busy} onClick={runReference}><Play size={14}/> Run simulation</button><button className="research-button reference-primary" disabled={busy} onClick={validateReference}><ClipboardCheck size={15}/> Validate results</button></div>}
 {mlActive&&<div className="reference-context ml-context">
 <div className="ml-summary"><Activity size={18}/><span><b>{csiWorkflow?'CSI Dataset + ML':generators.some(n=>n.params.mode==='canvas')?'Canvas Dataset + ML':generators.length?'Dataset Generator + ML':'ML Predictor workflow'}</b><small>{mlData?mlData.rows.length+' rows · '+mlData.columns.length+' columns · '+datasetSourceLabel(mlData):'No dataset attached'} · {project.predictor_model?'Frozen '+project.predictor_model.algorithm+' attached':'No frozen model'}</small></span></div>
 <div className="ml-controls">
 <input ref={mlFileRef} type="file" accept=".csv,text/csv" aria-label="ML CSV file" hidden onChange={e=>uploadMLCSV(e.target.files?.[0])}/>
 <input ref={mlJsonRef} type="file" accept=".json,application/json" aria-label="ML dataset JSON file" hidden onChange={e=>uploadMLJSON(e.target.files?.[0])}/>
 <input ref={modelFileRef} type="file" accept=".json,application/json" aria-label="Predictor model JSON file" hidden onChange={e=>uploadPredictorModel(e.target.files?.[0])}/>
 {generators.length>0&&<button className="research-button dataset-primary" disabled={busy||generators.length!==1} onClick={()=>api('dataset-generate')} title="Generate a local dataset from the configured canvas scenario or independent CLI builder"><Database size={14}/> Generate dataset</button>}
 {rawAttached&&<button className="research-button dataset-primary" disabled={busy} onClick={()=>api('csi-window')} title="Build causal CSI lag windows using the connected Preprocessing settings"><Activity size={14}/> Prepare CSI windows</button>}
 <button className="research-button" disabled={busy} onClick={()=>mlFileRef.current?.click()}><FolderOpen size={14}/> Import CSV</button>
 <button className="research-button" disabled={busy} onClick={()=>mlJsonRef.current?.click()} title="Import a WaveFlow dataset JSON, including provenance"><ArrowUpFromLine size={14}/> Import dataset JSON</button>
 {mlData&&<button className="research-button" disabled={busy} onClick={()=>{setTab('Dataset');setBottomOpen(false)}}><Eye size={14}/> View dataset</button>}
 {mlData&&<button className="research-button ml-icon" disabled={busy} onClick={removeDataset} title="Remove ML dataset" aria-label="Remove ML dataset"><Trash2 size={14}/></button>}
 <button className="research-button" disabled={busy||predictors.length!==1} onClick={()=>modelFileRef.current?.click()}><ArrowUpFromLine size={14}/> Import model</button>
 {project.predictor_model&&<><button className="research-button ml-icon" disabled={busy} onClick={downloadPredictorModel} title="Export attached model" aria-label="Export attached model"><Download size={14}/></button><button className="research-button ml-icon" disabled={busy} onClick={removePredictorModel} title="Detach model" aria-label="Detach model"><Trash2 size={14}/></button></>}
 <button className="research-button reference-primary" disabled={busy||!mlData||rawAttached||predictors.length!==1} onClick={()=>api('ml-train')}><Play size={14}/> Train model</button>
 <button className="research-button" disabled={busy||!mlData||rawAttached||!project.predictor_model||predictors.length!==1} onClick={()=>api('ml-predict')}><Activity size={14}/> Run prediction</button>
 {hasBeamBridge&&!csiWorkflow&&<button className="research-button" disabled={busy||!mlData||!project.predictor_model||project.predictor_model.task!=='regression'||predictors.length!==1} onClick={()=>api('ml-beam-evaluate')} title="Evaluate a numeric predicted azimuth using the native RF engine"><Radio size={14}/> Evaluate ML beam</button>}
 </div></div>}
 <div className="work-area">
  <aside className="toolbox"><div className="panel-heading"><b><Layers size={15}/> Component library</b><span>{CATALOG.length}</span></div><div className="search"><Search size={15}/><input aria-label="Search component library" placeholder="Search components…" value={query} onChange={e=>setQuery(e.target.value)}/></div>
  <div className="palette-scroll">{Array.from(new Set(CATALOG.map(c=>c.group))).map(group=>{const items=CATALOG.filter(c=>c.group===group&&[c.label,c.description,c.group,c.type].join(' ').toLowerCase().includes(query.toLowerCase()));if(!items.length)return null;return <section key={group}><button className="group-heading" onClick={()=>setCollapsed(c=>({...c,[group]:!c[group]}))}>{collapsed[group]?<ChevronRight size={13}/>:<ChevronDown size={13}/>} {group.toUpperCase()} <span>{items.length}</span></button>{!collapsed[group]&&items.map(item=><button className="palette-item" key={item.type} draggable onDragStart={e=>{e.dataTransfer.setData('application/waveflow-type',item.type);e.dataTransfer.effectAllowed='copy'}} onClick={()=>addNode(item.type)} title={item.description}><span className="palette-symbol">{iconFor(item.type)}</span><span className="palette-label">{item.label}<small>{item.description}</small></span>{item.planned&&<span className="plan-dot" title="Design-only component"/>}<Plus className="add-icon" size={12}/></button>)}</section>})}</div>
  <div className="domain-legend"><div className="tiny-header">TYPED CONNECTIONS</div>{Object.entries(COLORS).map(([k,c])=><div key={k}><i style={{background:c}}/> {k==='ml'?'ML features':k==='rf'?'RF signal':k==='sensor'?'Sensor data':'Control signal'}</div>)}<small>Planned blocks are design-only.</small></div></aside>
  <main className="center"><div className="workspace-tabs">{(['Schematic','Environment 2D','Scene 3D','Research results',...(mlActive||mlData||tab==='Dataset'?['Dataset']:[])] as View[]).map(t=><button key={t} className={tab===t?'selected':''} onClick={()=>setTab(t)}>{t==='Schematic'?<Grid2X2 size={14}/>:t==='Scene 3D'?<Box size={14}/>:t==='Research results'?<FlaskConical size={14}/>:t==='Dataset'?<Database size={14}/>:<Crosshair size={14}/>} {t}</button>)}<span className="view-summary">{project.nodes.length} components · {project.edges.length} links</span></div>
  <div className="canvas-area">{tab==='Schematic'?<ReactFlowProvider key={projectEpoch}><Schematic project={project} selected={selected} onSelect={setSelected} commit={commit} onAdd={addNode} onInvalid={message} snap={snap} dark={dark}/></ReactFlowProvider>:tab==='Environment 2D'?<Spatial project={project} select={selected} onSelect={setSelected} onMove={(id,x,y)=>commit({...project,nodes:project.nodes.map(n=>n.id===id?{...n,x,y}:n)})} path={activePath} dark={dark}/>:tab==='Dataset'?<DatasetViewer dataset={mlData} rawSnapshot={rawSnapshot} busy={busy} canConfigure={predictors.length===1&&!project.predictor_model&&!project.nodes.some(n=>n.type==='controller')} onConfigure={configureGeneratedPredictor} onGenerate={generators.length===1?()=>api('dataset-generate'):undefined} onImport={()=>mlFileRef.current?.click()}/>:tab==='Research results'?<ResearchResults template={referenceRun&&isMLAction(referenceRun.action)?null:template} project={{...project,selection}} report={validationReport} run={referenceRun} busy={busy} onOpen={()=>setLibraryOpen(true)} onRun={runReference} onValidate={validateReference} onAttachModel={model=>attachPredictorModel(model,true)}/>:<React.Suspense fallback={<div className="empty-state">Loading 3D scene…</div>}><Scene3D nodes={project.nodes} dark={dark} activePath={activePath}/></React.Suspense>}</div>
  <div className="dock-control" onPointerDown={e=>{const start=e.clientY,h=dockHeight;e.currentTarget.setPointerCapture(e.pointerId);e.currentTarget.onpointermove=ev=>{setDockHeight(Math.min(460,Math.max(145,h+start-ev.clientY)));setBottomOpen(true)};e.currentTarget.onpointerup=()=>{e.currentTarget.onpointermove=null;e.currentTarget.onpointerup=null}}}/>
  <div className="dock" style={{height:bottomOpen?dockHeight:35}}><div className="dock-tabs">{dockTabs.map(t=><button className={dock===t?'selected':''} key={t} onClick={()=>{setDock(t);setBottomOpen(true)}}>{t==='Terminal'&&<SquareTerminal size={13}/>} {t}</button>)}<div className="dock-actions"><button title="Pop out instrument" disabled={dock==='Terminal'} onClick={()=>{setFloating(dock);setFloatingPos({x:110,y:120})}}><Maximize2 size={13}/></button><button title="Collapse or expand lower panel" onClick={()=>setBottomOpen(!bottomOpen)}>{bottomOpen?<Minus size={15}/>:<ChevronDown size={15}/>}</button></div></div>{bottomOpen&&<div className="dock-content" ref={outputRef}>{renderDock(dock)}</div>}</div>
  </main>
  <aside className="inspector"><div className="panel-heading"><b><SettingsIcon size={15}/> Properties</b>{selectedNode&&<span>COMPONENT</span>}</div><div className="inspector-scroll">
   {selectedNode?<><div className="component-head"><span className="big-symbol" style={{color:nodeColor(selectedNode)}}>{iconFor(selectedNode.type)}</span><div><b>{selectedNode.name}</b><small>{catalog(selectedNode.type).label}</small></div><button title="Delete selected component" onClick={remove}><Trash2 size={15}/></button></div>{catalog(selectedNode.type).planned&&<div className="planned-warning">Design-only · runtime planned for later release.</div>}<div className="property-group"><div className="tiny-header">IDENTITY</div>{inspectorInput('Name','name',selectedNode.name)}{!canvasGenerator&&<>{inspectorInput('X position (m)','x',selectedNode.x)}{inspectorInput('Y position (m)','y',selectedNode.y)}{inspectorInput('Z position (m)','z',selectedNode.z)}</>}</div><div className={'property-group'+(canvasGenerator?' canvas-generator-fields':'')}><div className="tiny-header">PARAMETERS</div>{canvasGenerator&&<div className="canvas-generator-context"><b>Current RF scene · {project.settings.engine.toUpperCase()}</b><p>{selection.ap||'Select AP'} → {canvasPanelNames().join(' / ')||'No connected RIS paths'} → {selection.ue||'Select UE'}</p><small>{csiGenerator?'SimRIS 28/73 GHz · 2–16 RIS side. Up to 200 frames per trajectory; frames × trajectories × panels ≤ 1600. History × channel features ≤ 32. Speed × frame interval must be below half wavelength.':'Uses physical coordinates, RF wiring and Simulation setup. Dragging schematic blocks does not move them in metres.'}</small></div>}{Object.entries(selectedNode.type==='dataset-generator'?{...catalog('dataset-generator').params,...selectedNode.params}:selectedNode.type==='controller'&&mlActive?{predictionRow:0,target:'',...selectedNode.params}:selectedNode.type==='ml-predictor'?{...selectedNode.params,splitMode:selectedNode.params.splitMode??'auto'}:selectedNode.type==='features'&&csiWorkflow?{history:4,horizon:2,...selectedNode.params}:selectedNode.params).map(([k,v])=>selectedNode.type==='dataset-generator'?generatorParamControl(k,v):((['ml-predictor','data-input','prediction-output'].includes(selectedNode.type)||mlActive&&['features','controller'].includes(selectedNode.type))?mlParamControl(k,v):inspectorInput(({freqGHz:'Frequency (GHz)',powerDbm:'TX power (dBm)',bandwidthMHz:'Bandwidth (MHz)',arraySize:'Array size (N × N)',bits:'Phase bits',maxAngle:'Max steer (°)',normalAngle:'Normal (°)',noiseFigureDb:'Noise figure (dB)',gainDb:'Gain (dB)',endX:'End X (m)',endY:'End Y (m)',attenuationDb:'Attenuation (dB)'} as any)[k]??k,k,v,true)))}</div>{mlActive&&['data-input','dataset-generator','ml-predictor','features','prediction-output','controller'].includes(selectedNode.type)&&<div className="property-group ml-inspector"><div className="tiny-header">ML WORKFLOW</div>{mlData?<><p><b>{mlData.rows.length} rows</b> · {mlData.columns.length} columns</p><p className="ml-columns">{mlData.columns.join(', ')}</p></>:<p>Generate a dataset or import a local CSV/JSON before training or prediction.</p>}{selectedNode.type==='dataset-generator'&&(csiGenerator?<><p>Generate persistent time-varying complex CSI along independent moving trajectories. History and forecast horizon are measured in frames. Lag 0 is the current observation; future values are regression targets only.</p><p>SimRIS LOS with geometric range phase, or reduced correlated Rician variation. This is a narrowband synthetic model, not a full spatially consistent 3GPP model. Use 28 or 73 GHz and a sufficiently small interval for speed. Up to two wired RIS paths or one panel with grouped element CSI.</p><p>LiDAR centroid mode requires one LiDAR and Human marker and assumes association; it is not a detector or measured point cloud. For training use the Dataset viewer's suggested columns.</p><p>Export the raw CSI separately to prepare alternative windows without resimulation.</p></>:canvasGenerator?<><p>Generate from the selected AP/UE and wired AP → RIS → UE paths. AP and RIS positions stay fixed. Offsets vary the UE relative to its base (or a human marker). Linear sweeps run across the same rows, not a Cartesian product.</p><p>Human mode moves a virtual UE to the marker; it is not LiDAR or body-blockage simulation. Wall translation moves the full wall geometry. SimRIS does not model walls; check actual engine and fallback in the dataset.</p><p>Maximum {project.settings.engine==='simris'?'60 rows / 180':'200 rows / 600'} native link evaluations, up to 4 parallel RIS panels. Each panel is evaluated separately.</p><p>Generation attaches a new table without changing the scene or frozen model. Connect Rows → Preprocessing → ML Predictor and apply the suggested target in Dataset.</p></>:<><p>Generate using the native CLI dataset builders, independent of the canvas. Generation replaces the attached table, not the frozen model. Connect Rows → Preprocessing → ML Predictor.</p><p>Maximum 5,000 rows for geometry / static and 200 rows for SimRIS. SimRIS uses its CLI fixed RF budget (20 dBm, 3 dBi gains, 20 MHz, NF 6 dB, 2-bit phases), indoor bounds and a scan step of 5–30°.</p><p>best_angle is a local deflection, not absolute azimuth. Geometry and SimRIS labels are simulation-derived, not measured data.</p></>)}{selectedNode.type==='ml-predictor'&&<p>Specify comma-separated feature and target names. {csiWorkflow?'Auto holdout separates independent trajectories; chronological holdout purges overlapping history/target windows. Do not use future targets or metadata as features.':'Use a capture group for group-disjoint holdout.'} Prediction never retrains the attached model.</p>}{selectedNode.type==='features'&&<p>{csiWorkflow?'With raw CSI attached, Prepare CSI windows uses the history and horizon above. ':' '}Scaling is fitted exclusively on the training split and stored in the frozen model.</p>}{selectedNode.type==='controller'&&<p>Use predicted-azimuth policy for regression targets in degrees; classification beam IDs are not angles.</p>}{selectedNode.type==='prediction-output'&&<p>Predictions and metrics appear in Research results; export the full prediction CSV there.</p>}</div>}</>:<div className="no-selection">Select a component to edit its properties.</div>}
   <div className="property-group simulation-settings"><div className="tiny-header">SIMULATION SETUP</div>{controlSelect('ap')}{controlSelect('ris')}{controlSelect('ue')}<label className="field"><span>Channel engine</span><select value={project.settings.engine} onChange={e=>patchSettings('engine',e.target.value)}><option value="lightris">LightRIS</option><option value="simris">SimRIS</option></select></label><label className="field"><span>Environment</span><select value={project.settings.environment} onChange={e=>patchSettings('environment',e.target.value)}><option value="indoor">Indoor</option><option value="outdoor">Outdoor</option></select></label><label className="field"><span>Scenario</span><select value={project.settings.scenario} onChange={e=>patchSettings('scenario',Number(e.target.value))}><option value={1}>1</option><option value={2}>2</option></select></label><label className="field"><span>Random seed</span><input type="number" min="0" value={project.settings.seed} onChange={e=>patchSettings('seed',Number(e.target.value))}/></label><label className="field"><span>Sweep algorithm</span><select value={project.settings.sweepAlgorithm} onChange={e=>patchSettings('sweepAlgorithm',e.target.value)}>{['linear','coarse-fine','hierarchical','de'].map(v=><option key={v}>{v}</option>)}</select></label><label className="field"><span>FOV (°)</span><input type="number" min="1" max="90" value={project.settings.fov} onChange={e=>patchSettings('fov',Number(e.target.value))}/></label><label className="field"><span>Step (°)</span><input type="number" min="1" max="90" value={project.settings.step} onChange={e=>patchSettings('step',Number(e.target.value))}/></label><label className="field"><span>Path algorithm</span><select value={project.settings.pathAlgorithm} onChange={e=>patchSettings('pathAlgorithm',e.target.value)}>{['dijkstra','astar','greedy','exhaustive'].map(v=><option key={v}>{v}</option>)}</select></label></div>{template&&Object.entries(project.settings).some(([k,v])=>!['engine','environment','scenario','seed','sweepAlgorithm','fov','step','pathAlgorithm','frequencyGHz'].includes(k)&&['number','string','boolean'].includes(typeof v))&&<div className="property-group"><div className="tiny-header">REFERENCE PARAMETERS</div>{Object.entries(project.settings).filter(([k,v])=>!['engine','environment','scenario','seed','sweepAlgorithm','fov','step','pathAlgorithm','frequencyGHz'].includes(k)&&['number','string','boolean'].includes(typeof v)).map(([k,v])=><label key={k} className="field"><span>{k.replaceAll('_',' ').replace(/([a-z0-9])([A-Z])/g,'$1 $2')}</span>{typeof v==='boolean'?<select value={String(v)} onChange={e=>commit({...project,settings:{...project.settings,[k]:e.target.value==='true'}})}><option value="true">True</option><option value="false">False</option></select>:<input aria-label={k} type={typeof v==='number'?'number':'text'} step="any" value={String(v)} onChange={e=>commit({...project,settings:{...project.settings,[k]:typeof v==='number'?Number(e.target.value):e.target.value}})}/>}</label>)}</div>}<div className="inspector-note">Results come from the WaveFlow Python runtime. Geometry and wiring are independent views of the same project.</div>
  </div></aside>
 </div>
 {newOpen&&<ProjectWizard onClose={()=>setNewOpen(false)} onBrowse={()=>{setNewOpen(false);setLibraryOpen(true)}} onProject={p=>{replace(p);setNewOpen(false)}} onReference={t=>{loadReference(t);setNewOpen(false)}}/>}
 {libraryOpen&&<TemplateLibrary onClose={()=>setLibraryOpen(false)} onLoad={loadReference} activeId={project.referenceTemplateId}/>}
 <footer className="statusbar"><span><i className={busy?'running':''}/> {last}</span><span>Grid: {snap?'16 px':'free'} · Seed: {project.settings.seed} · {project.settings.engine.toUpperCase()} · Local workspace</span></footer>
 {floating&&<div className="floating" style={{left:floatingPos.x,top:floatingPos.y}}><header onPointerDown={e=>{const x=e.clientX-floatingPos.x,y=e.clientY-floatingPos.y;e.currentTarget.setPointerCapture(e.pointerId);e.currentTarget.onpointermove=ev=>setFloatingPos({x:Math.max(0,ev.clientX-x),y:Math.max(0,ev.clientY-y)});e.currentTarget.onpointerup=()=>{e.currentTarget.onpointermove=null;e.currentTarget.onpointerup=null}}}><b>{floating}</b><button onPointerDown={e=>e.stopPropagation()} onClick={()=>setFloating(null)} title="Close instrument"><X size={16}/></button></header><div className="floating-body">{renderDock(floating,true)}</div></div>}
 </div>
}
createRoot(document.getElementById('root')!).render(<Workspace/>);
