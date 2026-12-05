export type Domain = 'rf' | 'sensor' | 'ml' | 'control';
export type Port = { id: string; label: string; domain: Domain; dir: 'in'|'out' };
export type Kind = 'ap'|'ris'|'ue'|'wall'|'rf-source'|'amp'|'filter'|'attenuator'|'rf-receiver'|'lidar'|'camera'|'radar'|'human'|'features'|'ml'|'controller';
export type Params = Record<string, string|number|boolean>;
export interface Component { id:string; type:Kind; name:string; x:number; y:number; z:number; dx:number; dy:number; params:Params }
export interface Link { id:string; source:string; target:string; sourceHandle:string; targetHandle:string }
export interface Selection {ap:string;ris:string;ue:string}
export interface Project { version:1; name:string; nodes:Component[]; edges:Link[]; settings:Settings; selection?:Selection; referenceTemplateId?:string; dataset?:Record<string,unknown> }
export interface Settings { engine:'lightris'|'simris'; seed:number; sweepAlgorithm:string; fov:number; step:number; pathAlgorithm:string; environment:string; scenario:number; frequencyGHz:number }
export interface Entry { type:Kind; label:string; group:string; initials:string; description:string; params:Params; ports:Port[]; planned?:boolean }
const input=(domain:Domain,label:string=domain,id=domain+'-in'):Port=>({id,label,domain,dir:'in'});
const output=(domain:Domain,label:string=domain,id=domain+'-out'):Port=>({id,label,domain,dir:'out'});
export const COLORS:Record<Domain,string>={rf:'#1686ac',sensor:'#c78d29',ml:'#905ad8',control:'#189b83'};
export const CATALOG:Entry[]=[
 {type:'ap',label:'Access Point',group:'Wireless network',initials:'TX',description:'Wireless RF source',params:{freqGHz:5.8,powerDbm:20,bandwidthMHz:20},ports:[output('rf','RF out')]},
 {type:'ris',label:'Passive RIS',group:'Wireless network',initials:'RIS',description:'Configurable reflecting surface',params:{freqGHz:5.8,arraySize:16,bits:2,maxAngle:90,normalAngle:0},ports:[input('rf','RF in'),input('control','Phase'),output('rf','RF out')]},
 {type:'ue',label:'User Equipment',group:'Wireless network',initials:'RX',description:'Receiver / terminal',params:{noiseFigureDb:5},ports:[input('rf','RF in'),output('sensor','Metrics')]},
 {type:'wall',label:'Wall / obstacle',group:'Environment',initials:'W',description:'Environment obstruction',params:{endX:6,endY:4,attenuationDb:20},ports:[]},
 {type:'human',label:'Human target',group:'Environment',initials:'H',description:'Synthetic moving target',params:{height:1.7},ports:[]},
 {type:'rf-source',label:'RF Source',group:'RF chain',initials:'SRC',description:'RF cascade source',params:{freqGHz:5.8,powerDbm:0},ports:[output('rf','RF out')]},
 {type:'amp',label:'Amplifier / LNA',group:'RF chain',initials:'AMP',description:'Gain and noise figure',params:{gainDb:15,noiseFigureDb:2},ports:[input('rf','RF in'),output('rf','RF out')]},
 {type:'filter',label:'RF Filter',group:'RF chain',initials:'BPF',description:'Frequency-independent example stage',params:{gainDb:-2,noiseFigureDb:2},ports:[input('rf','RF in'),output('rf','RF out')]},
 {type:'attenuator',label:'Attenuator',group:'RF chain',initials:'ATT',description:'Passive loss stage',params:{gainDb:-3,noiseFigureDb:3},ports:[input('rf','RF in'),output('rf','RF out')]},
 {type:'rf-receiver',label:'RF Receiver',group:'RF chain',initials:'RX',description:'Cascade termination',params:{},ports:[input('rf','RF in')]},
 {type:'lidar',label:'LiDAR input',group:'Sensor & AI',initials:'LID',description:'Synthetic / imported LiDAR point clouds',params:{range:20,scanRate:10},ports:[output('sensor','Points')]},
 {type:'camera',label:'Camera input',group:'Sensor & AI',initials:'CAM',description:'Planned RGB / depth sensor',params:{fps:30},ports:[output('sensor','Frames')],planned:true},
 {type:'radar',label:'Radar input',group:'Sensor & AI',initials:'RAD',description:'Ideal range / Doppler in ISAC reference',params:{range:30},ports:[output('sensor','Returns')]},
 {type:'features',label:'Preprocessing',group:'Sensor & AI',initials:'FX',description:'Reference feature extraction',params:{method:'custom'},ports:[input('sensor','Sensor'),output('ml','Features')]},
 {type:'ml',label:'ML inference',group:'Sensor & AI',initials:'ML',description:'Reference ML estimator',params:{model:'reference'},ports:[input('ml','Features'),output('control','Estimate')]},
 {type:'controller',label:'Beam controller',group:'Sensor & AI',initials:'CTL',description:'Adaptive beam control',params:{policy:'adaptive'},ports:[input('control','Estimate'),output('control','Phase')]}
];
export const catalog=(k:Kind)=>CATALOG.find(e=>e.type===k)!;
export const settings:Settings={engine:'lightris',seed:42,sweepAlgorithm:'coarse-fine',fov:60,step:10,pathAlgorithm:'dijkstra',environment:'indoor',scenario:1,frequencyGHz:5.8};
export function createComponent(type:Kind,name:string,x:number,y:number,dx:number,dy:number,overrides:Params={}):Component{return {id:name,type,name,x,y,z:0,dx,dy,params:{...catalog(type).params,...overrides}}}
export function makeLink(source:string,target:string,sourceHandle='rf-out',targetHandle='rf-in'):Link{return {id:crypto.randomUUID(),source,target,sourceHandle,targetHandle}}
export const blank=():Project=>({version:1,name:'Untitled project',nodes:[],edges:[],settings:{...settings}});
export function preset(key:string):Project{
 const p=blank();
 if(key==='cascade'){
 p.name='RF receive cascade';
 p.nodes=[createComponent('rf-source','SRC1',0,0,40,90),createComponent('amp','LNA1',0,0,270,90),createComponent('filter','BPF1',0,0,500,90),createComponent('rf-receiver','RX1',0,0,730,90)];
 p.edges=p.nodes.slice(1).map((n,i)=>makeLink(p.nodes[i].id,n.id));
 }else{
 p.name=key==='multi'?'Multi-RIS corridor':key==='direct'?'Direct-link reference':'Indoor RIS / reference';
 p.nodes=[createComponent('ap','AP1',0,2,35,120),createComponent('ue','UE1',8,8,540,120)];
 if(key!=='direct'){
 p.nodes.splice(1,0,createComponent('ris','RIS1',5,2,285,120));
 p.edges=[makeLink('AP1','RIS1'),makeLink('RIS1','UE1')];
 if(key==='multi'){p.nodes.push(createComponent('ris','RIS2',6,6,285,310));p.edges.push(makeLink('RIS1','RIS2'),makeLink('RIS2','UE1'));}
 }else p.edges=[makeLink('AP1','UE1')];
 }
 return p;
}
export function validConnection(p:Project,c:{source?:string|null;target?:string|null;sourceHandle?:string|null;targetHandle?:string|null},exclude?:string):boolean{
 if(!c.source||!c.target||c.source===c.target)return false;
 const a=p.nodes.find(n=>n.id===c.source), b=p.nodes.find(n=>n.id===c.target);
 if(!a||!b)return false;
 const out=catalog(a.type).ports.find(port=>port.id===c.sourceHandle&&port.dir==='out');
 const inp=catalog(b.type).ports.find(port=>port.id===c.targetHandle&&port.dir==='in');
 if(!out||!inp||out.domain!==inp.domain)return false;
 if(p.edges.some(e=>e.id!==exclude&&e.source===c.source&&e.target===c.target&&e.sourceHandle===c.sourceHandle&&e.targetHandle===c.targetHandle))return false;
 if(out.domain==='rf'){
 const visit=(id:string,seen:Set<string>):boolean=>{if(id===c.source)return true;if(seen.has(id))return false;seen.add(id);return p.edges.filter(e=>e.id!==exclude&&e.source===id&&e.sourceHandle==='rf-out').some(e=>visit(e.target,seen))};
 if(visit(c.target,new Set()))return false;
 }
 return true;
}
export function parseProject(value:unknown):Project{
 if(!value||typeof value!=='object')throw Error('Expected a WaveFlow project object.');
 const v=value as Partial<Project>;if(v.version!==1||!Array.isArray(v.nodes)||!Array.isArray(v.edges))throw Error('Unsupported project schema.');
 if(v.nodes.length>100||v.edges.length>250)throw Error('Project exceeds Studio limits.');
 const ids=new Set<string>(),names=new Set<string>();
 for(const n of v.nodes){if(!n||typeof n.id!=='string'||!n.id||ids.has(n.id)||typeof n.name!=='string'||!n.name||names.has(n.name)||!CATALOG.some(c=>c.type===n.type)||![n.x,n.y,n.z,n.dx,n.dy].every(Number.isFinite)||!n.params||typeof n.params!=='object'||Array.isArray(n.params)||Object.values(n.params).some(v=>!['string','number','boolean'].includes(typeof v)||(typeof v==='number'&&!Number.isFinite(v))))throw Error('Invalid component in project.');ids.add(n.id);names.add(n.name);}
 const project:Project={version:1,name:String(v.name||'Imported project'),nodes:v.nodes,edges:[],settings:{...settings,...v.settings}};
 if(!['lightris','simris'].includes(project.settings.engine)||!Number.isInteger(project.settings.seed)||project.settings.seed<0||!Number.isFinite(project.settings.fov)||project.settings.fov<1||project.settings.fov>180||!Number.isFinite(project.settings.step)||project.settings.step<=0||!Number.isFinite(project.settings.frequencyGHz)||project.settings.frequencyGHz<=0)throw Error('Invalid simulation settings.');
 if(v.referenceTemplateId!==undefined){if(typeof v.referenceTemplateId!=='string'||v.referenceTemplateId.length>128||!/^[a-z0-9_-]+$/i.test(v.referenceTemplateId))throw Error('Invalid reference template ID.');project.referenceTemplateId=v.referenceTemplateId;}
 if(v.selection!==undefined){const sel=v.selection;if(!sel||typeof sel!=='object'||!['ap','ris','ue'].every(k=>typeof sel[k as keyof Selection]==='string'))throw Error('Invalid endpoint selection.');project.selection={ap:sel.ap,ris:sel.ris,ue:sel.ue};}
 if(v.dataset!==undefined){if(!v.dataset||typeof v.dataset!=='object'||Array.isArray(v.dataset)||!['waveflow-deepsense-v1','waveflow-jrdb-v1'].includes(String(v.dataset.schema)))throw Error('Unsupported dataset schema.');project.dataset=v.dataset;}
 const edgeIds=new Set<string>();
 for(const e of v.edges){if(!e||typeof e.id!=='string'||edgeIds.has(e.id)||!validConnection(project,e))throw Error('Invalid or duplicate connection in project.');edgeIds.add(e.id);project.edges.push(e);}
 return project;
}
