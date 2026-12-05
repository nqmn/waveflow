import {useEffect,useRef,useState} from 'react';
import {ArrowLeft,ArrowRight,BookOpen,FilePlus2,Workflow,X} from 'lucide-react';
import {blank,catalog,parseProject,preset,type Project} from './model';
import {getReferenceTemplate,type ReferenceTemplate} from './Research';
import './wizard.css';

type Starter = {id:string; title:string; detail:string; reference?:boolean; next:string};
const starters:Starter[]=[
 {id:'direct',title:'Direct link',detail:'An AP and receiver with no RIS.',next:'Run Direct to inspect link power and SNR.'},
 {id:'indoor',title:'Single RIS beamforming',detail:'AP → RIS → UE with the LightRIS model.',next:'Run Connect or Sweep.'},
 {id:'multi',title:'Multi-RIS path analysis',detail:'Two panels and a receiver in a corridor.',next:'Run Paths to compare routes.'},
 {id:'cascade',title:'RF receive cascade',detail:'A wired source, amplifier, filter and receiver.',next:'Run Cascade to inspect gain and noise figure.'},
 {id:'csi-dataset',title:'CSI forecasting',detail:'SimRIS time series with a ready-to-train predictor.',next:'Generate dataset, then Train model. Results are simulated, not SDR measurements.'},
 {id:'canvas-dataset',title:'Canvas Dataset + ML',detail:'Generate labelled RF data from the canvas geometry.',next:'Generate dataset, inspect inputs, then Train model.'},
 {id:'dataset-generator',title:'Native Dataset + ML',detail:'Generate the native RF dataset and train a tabular model.',next:'Generate dataset, then Train model.'},
 {id:'ml-predictor',title:'Standalone ML Predictor',detail:'A tabular pipeline with a synthetic starter dataset.',next:'Train model, or import your CSV first.'},
 {id:'ml-beam',title:'ML beamforming',detail:'Train a synthetic angle predictor and evaluate a configured RIS link.',next:'Train and attach the model, then Evaluate ML beam.'},
 {id:'05-lidar-human',title:'LiDAR-assisted beamforming',detail:'Load the synthetic LiDAR reference experiment.',next:'Run simulation and Validate results.',reference:true},
 {id:'22-csi-predictive-beam',title:'Predictive RIS beamforming',detail:'Load the CSI phase-policy reference experiment.',next:'Run simulation and Validate results.',reference:true},
 {id:'09-johari-2025',title:'Johari 2025 SDR replay',detail:'Load the published-metric calculation replay, not live SDR.',next:'Run simulation and Validate results. The original BER mismatch is retained.',reference:true},
];

type Props={onClose:()=>void;onBrowse:()=>void;onProject:(p:Project)=>void;onReference:(t:ReferenceTemplate)=>void};

export function ProjectWizard({onClose,onBrowse,onProject,onReference}:Props){
 const [step,setStep]=useState(0);
 const [selected,setSelected]=useState<Starter>(starters[0]);
 const [name,setName]=useState('');
 const [seed,setSeed]=useState('42');
 const [environment,setEnvironment]=useState<'indoor'|'outdoor'>('indoor');
 const [preview,setPreview]=useState<Project|null>(null);
 const [busy,setBusy]=useState(false);
 const [error,setError]=useState('');
 const dialog=useRef<HTMLDialogElement>(null);
 const title=useRef<HTMLHeadingElement>(null);
 const mounted=useRef(true);
 const abort=useRef<AbortController|null>(null);
 useEffect(()=>{
   mounted.current=true;
   const target=dialog.current;
   target?.showModal();
   return()=>{mounted.current=false;abort.current?.abort();target?.close()};
 },[]);
 useEffect(()=>{title.current?.focus()},[step]);
 const seedNumber=Number(seed);
 const validSeed=/^\d+$/.test(seed)&&Number.isInteger(seedNumber)&&seedNumber>=0&&seedNumber<=4294967295;
 const environmentEditable=['direct','indoor','multi'].includes(selected.id);
 const choose=(item:Starter)=>{
   setSelected(item);setName(item.reference?'':preset(item.id).name);
   setSeed('42');setEnvironment('indoor');setPreview(null);setError('');setStep(2);
 };
 const review=()=>{
   if(!selected.reference){
     if(!validSeed||!name.trim())return;
     const project=preset(selected.id);
     project.name=name.trim();
     project.settings.seed=seedNumber;
     if(environmentEditable)project.settings.environment=environment;
     try{setPreview(parseProject(project))}catch(e){setError((e as Error).message);return}
   }
   setError('');setStep(3);
 };
 const create=async()=>{
   if(preview&&!selected.reference){onProject(preview);return}
   if(!selected.reference||busy)return;
   setError('');setBusy(true);
   const c=new AbortController();abort.current=c;
   try{
     const reference=await getReferenceTemplate(selected.id,c.signal);
     if(mounted.current&&!c.signal.aborted)onReference(reference);
   }catch(e){if(mounted.current&&!c.signal.aborted)setError((e as Error).message)}
   finally{if(mounted.current&&!c.signal.aborted)setBusy(false)}
 };
 return <dialog ref={dialog} className="project-wizard" aria-labelledby="project-wizard-title"
  onCancel={e=>{e.preventDefault();onClose()}}>
  <header>
   <div><span className="wizard-kicker">WAVEFLOW STUDIO {step>0?' / STEP '+step+' OF 3':''}</span>
    <h2 id="project-wizard-title" ref={title} tabIndex={-1}>{['New project','Choose a workflow','Configure project','Review project'][step]}</h2>
   </div>
   <button type="button" className="wizard-close" aria-label="Close new project" onClick={onClose}><X size={21}/></button>
  </header>
  <div className="wizard-content">
   {step===0&&<div className="wizard-options">
    <button type="button" onClick={()=>setStep(1)}><Workflow/><strong>Guided Wizard</strong><span>Choose, configure and review a starting workflow.</span></button>
    <button type="button" onClick={onBrowse}><BookOpen/><strong>Reference Templates</strong><span>Open a frozen experiment and compare its results.</span></button>
    <button type="button" onClick={()=>onProject(blank())}><FilePlus2/><strong>Blank / Advanced</strong><span>Start with an empty, editable canvas.</span></button>
   </div>}
   {step===1&&<div className="wizard-options">{starters.map(item=>
    <button type="button" key={item.id} onClick={()=>choose(item)}><strong>{item.title}</strong><span>{item.detail}</span></button>
   )}</div>}
   {step===2&&<form id="wizard-config" onSubmit={e=>{e.preventDefault();review()}}>
    <h3>{selected.title}</h3><p>{selected.detail}</p>
    {selected.reference?<p className="wizard-note">The reference configuration stays unchanged. Studio opens an editable copy and preserves the original validation targets.</p>:<div className="wizard-fields">
     <label>Project name<input required maxLength={80} value={name} onChange={e=>setName(e.target.value)}/></label>
     <label>Random seed<input required inputMode="numeric" value={seed} onChange={e=>setSeed(e.target.value)} aria-invalid={!validSeed}/></label>
     {!validSeed&&<p className="wizard-error" role="alert">Use a whole number from 0 to 4294967295.</p>}
     {environmentEditable&&<label>Environment<select value={environment} onChange={e=>setEnvironment(e.target.value==='outdoor'?'outdoor':'indoor')}><option value="indoor">Indoor</option><option value="outdoor">Outdoor</option></select></label>}
    </div>}
   </form>}
   {step===3&&<>
    <h3>{preview?.name??selected.title}</h3>
    {preview?<dl className="wizard-review"><dt>Components</dt><dd>{preview.nodes.length}</dd><dt>Connections</dt><dd>{preview.edges.length}</dd>
      <dt>Seed</dt><dd>{preview.settings.seed}</dd><dt>Setup</dt><dd>{[...new Set(preview.nodes.map(n=>catalog(n.type).label))].join(', ')}</dd></dl>
      :<p className="wizard-note">Original reference inputs, checks and tolerances will be kept unchanged.</p>}
    <p className="wizard-note"><b>After opening:</b> {selected.next}</p>
   </>}
   {error&&<p role="alert" className="wizard-error">{error}</p>}
  </div>
  <footer>
   {step>0&&<button type="button" disabled={busy} onClick={()=>{setError('');setStep(step-1)}}><ArrowLeft size={16}/> Back</button>}
   {step===0&&<button type="button" onClick={onClose}>Cancel</button>}
   <span className="wizard-spacer"/>
   {step===2&&<button type="submit" form="wizard-config" className="wizard-primary" disabled={!selected.reference&&(!validSeed||!name.trim())}>Review <ArrowRight size={16}/></button>}
   {step===3&&<button type="button" className="wizard-primary" disabled={busy} onClick={create}>{busy?'Loading reference…':selected.reference?'Load reference':'Create project'} <ArrowRight size={16}/></button>}
  </footer>
 </dialog>;
}
