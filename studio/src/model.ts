export type Domain = 'rf' | 'sensor' | 'ml' | 'control' | 'iq' | 'reference';
export type Port = { id: string; label: string; domain: Domain; dir: 'in'|'out' };
export type Kind = 'ap'|'ris'|'ue'|'wall'|'rf-source'|'amp'|'filter'|'attenuator'|'rf-receiver'|'lidar'|'camera'|'radar'|'human'|'features'|'ml'|'controller'|'data-input'|'dataset-generator'|'ml-predictor'|'prediction-output'|'beam-sweep'|'codebook'|'phase-controller'|'rf-metrics'|'waveform-analysis'|'path-selection'|'rf-analysis'|'measurement-replay'|'measurement-analysis'|'quantization-analysis'|'lidar-study-source'|'lidar-study-detector'|'lidar-study-evaluation'|'isac-trajectory'|'isac-lidar-series'|'isac-radar-series'|'isac-codebook-evaluation'|'multiuser-scene'|'multiuser-channel'|'multiuser-gnn'|'research-dataset'|'beam-ranking-model'|'pedestrian-phase-model'|'csi-policy'|'control-delay'|'iq-tx'|'iq-channel'|'iq-ris'|'iq-gain'|'iq-filter'|'iq-noise'|'iq-combine'|'iq-rx';
export type Params = Record<string, string|number|boolean>;
export interface Component { id:string; type:Kind; name:string; x:number; y:number; z:number; dx:number; dy:number; params:Params }
export interface Link { id:string; source:string; target:string; sourceHandle:string; targetHandle:string }
export interface Selection {ap:string;ris:string;ue:string}
export interface Project { version:1; name:string; nodes:Component[]; edges:Link[]; settings:Settings; selection?:Selection; referenceTemplateId?:string; dataset?:Record<string,unknown>; predictor_model?:PredictorArtifact; predictor_models?:Record<string,PredictorArtifact>; datasets?:Record<string,MLDataset> }
export type MLTask='classification'|'regression';
export const ML_ALGORITHMS=['decision-tree','random-forest','logistic','ridge','knn','mlp'] as const;
export type MLAlgorithm=typeof ML_ALGORITHMS[number];
export type PreprocessMethod='standardize'|'minmax'|'none';
export interface PredictorArtifact extends Record<string,unknown> {
 schema:'waveflow-predictor-v1'; algorithm:MLAlgorithm; task:MLTask; features:string[];targets:string[];
 preprocessing:{method:PreprocessMethod;offset:number[];scale:number[]};parameters:unknown
}
export interface MLDataset extends Record<string,unknown> {schema:'waveflow-ml-v1';columns:string[];rows:(number|string)[][];source_kind?:string}
export const isMLDataset=(dataset?:Record<string,unknown>):dataset is MLDataset=>dataset?.schema==='waveflow-ml-v1';
export function datasetSourceLabel(dataset:MLDataset):string{
 return dataset.source_kind==='generated-csi-raw'?'Generated raw temporal CSI':dataset.source_kind==='generated-csi'?'Generated temporal CSI simulation':dataset.source_kind==='prepared-csi'?'Prepared external CSI windows':dataset.source_kind==='generated-rf'?(datasetProvenance(dataset).mode==='canvas'?'Generated canvas RF simulation':'Generated RF simulation'):dataset.source_kind==='synthetic-demo'?'Synthetic example':'Local dataset';
}
export function datasetProvenance(dataset?:MLDataset):Record<string,unknown>{
 const p=dataset?.provenance;return p&&typeof p==='object'&&!Array.isArray(p)?p as Record<string,unknown>:{};
}
export function exportDatasetCSV(dataset:MLDataset):string{
 // Preserve full numeric precision; protect textual spreadsheet-formula cells.
 // JSON export retains unmodified textual values and generation provenance.
 const cell=(v:number|string)=>{const s=typeof v==='string'&&/^[=+\-@\t\r]/.test(v)?"'"+v:String(v);return '"'+s.replaceAll('"','""')+'"';};
 return [dataset.columns,...dataset.rows].map(row=>row.map(cell).join(',')).join('\n')+'\n';
}
export const DATASET_MODES=['canvas','csi-time-series','ris-aware','stratified','static','simris'] as const;
export const CSI_DATASET_DEFAULTS:Params={
 profile:'effective',trajectoryCount:6,dtMs:2,speedMps:1,headingDeg:0,
 positionJitterM:.4,headingJitterDeg:30,history:4,horizon:2,
 channelModel:'rician',kFactorDb:20,groupCount:2,includeDirect:true,sensorMode:'none',
};
export function rawCSIColumns(columns:string[]):string[]|undefined{
 if(!['trajectory_id','step','time_s'].every(c=>columns.includes(c))||columns.includes('anchor_step'))return undefined;
 const parts=columns.filter(c=>/^csi_[A-Za-z0-9_]+_(re|im)$/.test(c));
 const channels=parts.filter(c=>c.endsWith('_re')).map(c=>c.slice(4,-3));
 return channels.length>0&&channels.length<=4&&parts.length===2*channels.length&&channels.every(ch=>columns.includes('csi_'+ch+'_im'))&&columns.every(c=>parts.includes(c)||['trajectory_id','step','time_s','lidar_x_m','lidar_y_m'].includes(c))&&columns.includes('lidar_x_m')===columns.includes('lidar_y_m')?channels:undefined;
}
export const CSI_META_COLUMNS=['trajectory_id','anchor_step','target_step','time_s','target_time_s'] as const;
// Infer only complete causal complex windows, including on CSV import. A CSV
// carries the sequence schema, not authenticated scene/channel provenance.
export function csiDatasetColumns(columns:string[],allowUnlabeled=false):{features:string[];targets:string[];channels:string[];history:number}|undefined{
 if(!CSI_META_COLUMNS.every(c=>columns.includes(c)))return undefined;
 const lag=columns.filter(c=>/^lag(?:0|[1-9][0-9]*)_[A-Za-z0-9_]+_(re|im)$/.test(c));
 const channels=lag.filter(c=>/^lag0_[A-Za-z0-9_]+_re$/.test(c)).map(c=>c.slice(5,-3));
 if(!channels.length||channels.length>4)return undefined;
 const history=Math.max(...lag.map(c=>Number(/^lag(\d+)_/.exec(c)?.[1])))+1;
 if(!Number.isInteger(history)||history<1||history>16)return undefined;
 const pairs=Array.from({length:history},(_,i)=>channels.flatMap(ch=>['re','im'].map(part=>'lag'+i+'_'+ch+'_'+part))).flat();
 const targets=channels.flatMap(ch=>['future_'+ch+'_re','future_'+ch+'_im']);
 const sensor=columns.includes('lidar_x_m')&&columns.includes('lidar_y_m')?['lidar_x_m','lidar_y_m']:[];
 const presentTargets=columns.filter(c=>/^future_[A-Za-z0-9_]+_(re|im)$/.test(c));
 const completeTargets=presentTargets.length===targets.length&&targets.every(c=>columns.includes(c));
 if(pairs.length!==lag.length||!pairs.every(c=>columns.includes(c))||!completeTargets&&!(allowUnlabeled&&!presentTargets.length)||pairs.length+sensor.length>32||columns.includes('lidar_x_m')!==columns.includes('lidar_y_m'))return undefined;
 // Keep the generated column order so frozen-model CSV reload is stable.
 return {features:columns.filter(c=>pairs.includes(c)||sensor.includes(c)),targets:columns.filter(c=>targets.includes(c)),channels,history};
}
export const CANVAS_DATASET_DEFAULTS:Params={
 panelMode:'selected',targetSource:'ue',humanName:'',sampling:'random',
 offsetXMin:-3,offsetXMax:3,offsetYMin:-3,offsetYMax:3,offsetZMin:0,offsetZMax:0,
 powerMode:'fixed',txPowerMin:10,txPowerMax:20,
 frequencyMode:'fixed',frequencyMin:5.8,frequencyMax:5.8,
 wallMotion:'fixed',wallOffsetXMin:-1,wallOffsetXMax:1,wallOffsetYMin:-1,wallOffsetYMax:1,
};
export const CANVAS_DATASET_FEATURES=['ue_x','ue_y','ue_z','tx_power_dbm','frequency_ghz','wall_dx','wall_dy'] as const;
export const DATASET_REGRESSION_FEATURES=['d_ap_ris','d_ris_ue','aoa_sin','aoa_cos'] as const;
export const DATASET_REGRESSION_TARGET='best_angle';
// A CSV cannot retain provenance, but an unmodified native column schema
// still supports the same feature suggestions as the generated JSON table.
export function suggestedBeamFeatures(dataset?:MLDataset):string[]|undefined{
 if(!dataset?.columns.includes(DATASET_REGRESSION_TARGET)||!DATASET_REGRESSION_FEATURES.every(c=>dataset.columns.includes(c)))return undefined;
 const declared=datasetProvenance(dataset).suggested_features;
 if(Array.isArray(declared)&&declared.length&&declared.every(c=>typeof c==='string'&&dataset.columns.includes(c)))return declared as string[];
 const probes=['d_ap_ris','aoa_sin','aoa_cos',...Array.from({length:8},(_,i)=>'probe_snr_'+i)];
 if(probes.every(c=>dataset.columns.includes(c)))return probes;
 if(['spec_sin','spec_cos','align_cos','align_sin'].every(c=>dataset.columns.includes(c)))return ['d_ris_ue'];
 return [...DATASET_REGRESSION_FEATURES];
}

export interface DatasetSuggestion {features:string[];target:string;targets?:string[];task:MLTask;canvas:boolean;csi?:boolean}
export function suggestedDatasetConfig(dataset?:MLDataset):DatasetSuggestion|undefined{
 if(!dataset)return undefined;
 const cols=dataset.columns,provenance=datasetProvenance(dataset);
 const csi=csiDatasetColumns(cols);
 if(csi)return {features:csi.features,target:csi.targets[0],targets:csi.targets,task:'regression',canvas:false,csi:true};
 // Recognise the native canvas column signature after CSV reload, when
 // provenance is no longer available. Do not recommend post-steering metrics.
 if(['beam_azimuth_deg','best_ris_index','sample_index','channel_seed','ris1_engine','ris1_snr_db',...CANVAS_DATASET_FEATURES].every(c=>cols.includes(c))){
  const declared=provenance.suggested_features;
  const features=Array.isArray(declared)&&declared.length&&declared.every(c=>typeof c==='string'&&(CANVAS_DATASET_FEATURES as readonly string[]).includes(c)&&cols.includes(c))?declared as string[]:CANVAS_DATASET_FEATURES.filter(c=>cols.includes(c));
  const classification=cols.includes('best_ris_index')&&cols.includes('ris2_snr_db');
  return {features,target:classification?'best_ris_index':'beam_azimuth_deg',task:classification?'classification':'regression',canvas:true};
 }
 const features=suggestedBeamFeatures(dataset);
 return features?.length?{features,target:DATASET_REGRESSION_TARGET,task:'regression',canvas:false}:undefined;
}

export const ML_ACTIONS=['ml-train','ml-predict','ml-beam-evaluate'] as const;
export const isMLAction=(a:string)=>ML_ACTIONS.some(action=>action===a);
export interface Settings { engine:'lightris'|'simris'; seed:number; sweepAlgorithm:string; fov:number; step:number; pathAlgorithm:string; environment:string; scenario:number; frequencyGHz:number }
export interface Entry { type:Kind; label:string; group:string; initials:string; description:string; params:Params; ports:Port[]; planned?:boolean }
const input=(domain:Domain,label:string=domain,id=domain+'-in'):Port=>({id,label,domain,dir:'in'});
const output=(domain:Domain,label:string=domain,id=domain+'-out'):Port=>({id,label,domain,dir:'out'});
export const COLORS:Record<Domain,string>={rf:'#1686ac',sensor:'#c78d29',ml:'#905ad8',control:'#189b83',iq:'#df647e',reference:'#8a8ea0'};
export const CATALOG:Entry[]=[
 {type:'ap',label:'Access Point',group:'Wireless network',initials:'TX',description:'Wireless RF source',params:{freqGHz:5.8,powerDbm:20,bandwidthMHz:20},ports:[output('rf','RF out')]},
 {type:'ris',label:'Passive RIS',group:'Wireless network',initials:'RIS',description:'Configurable reflecting surface',params:{freqGHz:5.8,arraySize:16,bits:2,maxAngle:90,normalAngle:0},ports:[input('rf','RF in'),input('control','Phase'),output('rf','RF out')]},
 {type:'ue',label:'User Equipment',group:'Wireless network',initials:'RX',description:'Receiver / terminal',params:{noiseFigureDb:5},ports:[input('rf','RF in'),output('sensor','Metrics')]},
 {type:'wall',label:'Wall / obstacle',group:'Environment',initials:'W',description:'Environment obstruction',params:{endX:6,endY:4,attenuationDb:20},ports:[]},
 {type:'human',label:'Human target',group:'Environment',initials:'H',description:'Synthetic moving target',params:{height:1.7},ports:[]},
 {type:'iq-tx',label:'Baseband I/Q transmitter',group:'Baseband I/Q',initials:'TX',description:'Seeded modulated complex envelope and pilot reference',params:{waveform:'qpsk',freqGHz:5.8,sampleRateMHz:1,powerDbm:20,payloadSymbols:128,pilotSymbols:16,subcarriers:64,cpSamples:16,ofdmSymbols:4},ports:[output('iq','I/Q out'),output('reference','Reference','ref-out')]},
 {type:'iq-channel',label:'I/Q free-space path',group:'Baseband I/Q',initials:'PATH',description:'Geometric direct path with complex phase and loss',params:{receiverId:'RX1',delayMode:'aligned'},ports:[input('iq','I/Q in'),output('iq','I/Q out')]},
 {type:'iq-ris',label:'I/Q passive RIS',group:'Baseband I/Q',initials:'RIS',description:'Quantized reflecting path with coherent field sum',params:{receiverId:'RX1',arraySize:8,bits:1,spacingLambda:.5,normalAngle:180,mode:'focus',uniformState:0,phaseStates:'[]',efficiency:1,delayMode:'aligned'},ports:[input('iq','I/Q in'),input('control','Beam cmd'),output('iq','I/Q out')]},
 {type:'iq-gain',label:'I/Q gain / loss',group:'Baseband I/Q',initials:'GAIN',description:'Apply complex-envelope amplitude gain',params:{gainDb:10},ports:[input('iq','I/Q in'),output('iq','I/Q out')]},
 {type:'iq-filter',label:'I/Q FIR filter',group:'Baseband I/Q',initials:'FIR',description:'Causal finite impulse response with complex taps',params:{taps:'[[1,0],[0.2,0]]'},ports:[input('iq','I/Q in'),output('iq','I/Q out')]},
 {type:'iq-noise',label:'I/Q additive noise',group:'Baseband I/Q',initials:'NOISE',description:'Seeded complex Gaussian noise',params:{noiseDbm:-95},ports:[input('iq','I/Q in'),output('iq','I/Q out')]},
 {type:'iq-combine',label:'I/Q coherent combiner',group:'Baseband I/Q',initials:'SUM',description:'Complex sum of compatible frames',params:{},ports:[input('iq','I/Q in'),output('iq','I/Q out')]},
 {type:'iq-rx',label:'Baseband I/Q receiver',group:'Baseband I/Q',initials:'RX',description:'Pilot CSI, equalized symbols and payload error metrics',params:{},ports:[input('iq','I/Q in'),input('reference','Reference','ref-in'),output('sensor','Metrics'),output('sensor','Rows','data-out')]},
 {type:'rf-source',label:'RF Source',group:'RF chain',initials:'SRC',description:'RF cascade source',params:{freqGHz:5.8,powerDbm:0},ports:[output('rf','RF out')]},
 {type:'amp',label:'Amplifier / LNA',group:'RF chain',initials:'AMP',description:'Gain and noise figure',params:{gainDb:15,noiseFigureDb:2},ports:[input('rf','RF in'),output('rf','RF out')]},
 {type:'filter',label:'RF Filter',group:'RF chain',initials:'BPF',description:'Frequency-independent example stage',params:{gainDb:-2,noiseFigureDb:2},ports:[input('rf','RF in'),output('rf','RF out')]},
 {type:'attenuator',label:'Attenuator',group:'RF chain',initials:'ATT',description:'Passive loss stage',params:{gainDb:-3,noiseFigureDb:3},ports:[input('rf','RF in'),output('rf','RF out')]},
 {type:'rf-receiver',label:'RF Receiver',group:'RF chain',initials:'RX',description:'Cascade termination & measurements',params:{},ports:[input('rf','RF in'),output('sensor','Metrics')]},
 {type:'lidar',label:'LiDAR input',group:'Sensor & AI',initials:'LID',description:'Synthetic or replayed point-cloud observations',params:{mode:'synthetic',target:'',range:20,scanRate:10,noiseStd:0.025,groundZ:0,association:'unassociated',featurePrefix:'',replayJson:''},ports:[output('sensor','Points')]},
 {type:'camera',label:'Camera input',group:'Sensor & AI',initials:'CAM',description:'Synthetic or replayed bearing observations (not RGB)',params:{mode:'synthetic',target:'',range:20,fps:30,yawDeg:0,pitchDeg:0,horizontalFovDeg:90,verticalFovDeg:60,bearingStdDeg:0.5,featurePrefix:'',replayJson:''},ports:[output('sensor','Bearing')]},
 {type:'radar',label:'Radar input',group:'Sensor & AI',initials:'RAD',description:'Synthetic or replayed range / Doppler',params:{mode:'synthetic',target:'',range:30,freqGHz:77,targetVelocityX:0,targetVelocityY:0,targetVelocityZ:0,rangeStd:0.02,radialVelocityStd:0.02,featurePrefix:'',replayJson:''},ports:[output('sensor','Returns')]},
 {type:'data-input',label:'Dataset input (CSV)',group:'Sensor & AI',initials:'DATA',description:'Local tabular data for a predictor',params:{datasetKey:''},ports:[output('sensor','Rows')]},
 {type:'dataset-generator',label:'Dataset Generator',group:'Sensor & AI',initials:'GEN',description:'Canvas RF, temporal CSI or native CLI data',params:{mode:'ris-aware',samples:100,output:'windowed',apId:'',risId:'',ueId:'',lidarId:'',seed:42,...CANVAS_DATASET_DEFAULTS,...CSI_DATASET_DEFAULTS,distanceMin:5,distanceMax:7,maxDeflection:180,xMin:0,xMax:20,yMin:0,yMax:20,zMin:.5,zMax:3,binsX:13,binsY:13,binsZ:3,txPower:20,apGain:3,ueGain:3,bandwidthMHz:20,noiseFigure:6,frequencyGHz:5.8,risElements:16,phaseBits:2,scanStep:5,scenario:1,apX:8,apY:10,apZ:.5,risX:15,risY:10,risZ:0},ports:[output('sensor','Rows')]},
 {type:'features',label:'Preprocessing',group:'Sensor & AI',initials:'FX',description:'Train-only scaling / reference features',params:{method:'standardize'},ports:[input('sensor','Sensor'),output('ml','Features')]},
 {type:'ml',label:'Reference ML inference',group:'Sensor & AI',initials:'ML',description:'Synthetic LiDAR detector or explicit geometric prior',params:{model:'synthetic-lidar-detector'},ports:[input('ml','Features'),output('control','Estimate')]},
 {type:'ml-predictor',label:'ML Predictor',group:'Sensor & AI',initials:'MLP',description:'Train or run a frozen tabular model',params:{mode:'auto',algorithm:'decision-tree',task:'classification',features:'range_m,azimuth_deg',targets:'beam_index',groupColumn:'',splitMode:'auto',testFraction:.25,seed:42},ports:[input('ml','Features'),output('control','Prediction')]},
 {type:'prediction-output',label:'Prediction output',group:'Sensor & AI',initials:'OUT',description:'Inspect / export predicted values',params:{},ports:[input('control','Prediction')]},
 {type:'controller',label:'Beam controller',group:'Sensor & AI',initials:'CTL',description:'Convert a typed estimate into a beam command',params:{policy:'position-azimuth',predictionRow:0,target:'',risId:''},ports:[input('control','Estimate'),output('control','Phase')]},
 {type:'beam-sweep',label:'Beam sweep',group:'RF analysis & control',initials:'SWP',description:'Native sweep for selected wireless path',params:{ap:'',ris:'',ue:'',algorithm:'coarse-fine',fov:60,step:10},ports:[output('control','Beam command')]},
 {type:'codebook',label:'Azimuth codebook',group:'RF analysis & control',initials:'CB',description:'Generate candidate absolute azimuths',params:{startDeg:-90,stopDeg:90,stepDeg:15},ports:[output('control','Angles')]},
 {type:'control-delay',label:'Control delay · 1 tick',group:'RF analysis & control',initials:'DLY',description:'Emit the previous tick’s beam command; temporal execution only',params:{initialAzimuthDeg:0},ports:[input('control','Next command'),output('control','Previous command')]},
 {type:'phase-controller',label:'Phase controller',group:'RF analysis & control',initials:'PH',description:'Configure or select an absolute steering angle',params:{mode:'azimuth',azimuthDeg:0,elevationDeg:0,beamIndex:0,predictionRow:0,target:''},ports:[input('control','Estimate / codebook'),output('control','Beam command')]},
 {type:'rf-metrics',label:'RF metric capture',group:'RF analysis & control',initials:'MET',description:'Collect native measurements as tabular rows',params:{columns:''},ports:[input('sensor','Metrics'),output('sensor','Rows')]},
 {type:'waveform-analysis',label:'Waveform analysis',group:'RF analysis & control',initials:'OFDM',description:'Native OFDM evaluation on selected path',params:{ap:'',ris:'',ue:''},ports:[output('sensor','Measurements')]},
 {type:'path-selection',label:'Path selection',group:'RF analysis & control',initials:'PATH',description:'Native wireless path estimator',params:{ap:'',ue:'',algorithm:'dijkstra'},ports:[output('sensor','Paths')]},
 // Computational blocks expose their actual batch-method inputs. A research
 // result is an inspectable sensor-domain artifact, not a hidden template action.
 {type:'rf-analysis',label:'RF Analysis',group:'RF analysis & control',initials:'RFA',description:'Beam, phase, combining, LOS and angle studies',params:{mode:'beam-pattern',paperEnvironment:'outdoor'},ports:[input('sensor','RF metrics'),output('sensor','Research result')]},
 {type:'measurement-replay',label:'SDR Measurement Replay',group:'RF analysis & control',initials:'SDR',description:'Replay explicit measured EVM and RSSI inputs',params:{paperEvmOffPct:57.30,paperEvmOnPct:24.39,paperRssiOffDbm:-56.82,paperRssiOnDbm:-43.71},ports:[output('sensor','Measurements')]},
 {type:'measurement-analysis',label:'EVM / BER Analysis',group:'RF analysis & control',initials:'EVM',description:'Recompute SDR signal-quality metrics',params:{},ports:[input('sensor','Measurements'),output('sensor','Research result')]},
 {type:'quantization-analysis',label:'Binary Quantization Analysis',group:'RF analysis & control',initials:'QAN',description:'Published fixed 1×256 binary array, seeded comparison',params:{liuSeed:42},ports:[output('sensor','Research result')]},
 {type:'lidar-study-source',label:'Synthetic LiDAR study source',group:'Sensor & AI',initials:'LSS',description:'Generate synthetic cloud and calibrated scene configuration',params:{target:'Human1',range:20,noiseStd:.025,groundZ:0},ports:[output('sensor','LiDAR study')]},
 {type:'lidar-study-detector',label:'Calibrated LiDAR detector',group:'Sensor & AI',initials:'LSD',description:'Fit and score the bounded synthetic detector',params:{},ports:[input('sensor','LiDAR study'),output('sensor','Detector evidence')]},
 {type:'lidar-study-evaluation',label:'Sensor / beam evaluation',group:'Sensor & AI',initials:'LSE',description:'Localization, tracking and learned beam comparison',params:{mode:'lidar',frames:'',frameInterval:'',codebookStep:''},ports:[input('sensor','Detector + RF'),output('sensor','Research result')]},
 {type:'isac-trajectory',label:'ISAC trajectory',group:'Sensor & AI',initials:'TRJ',description:'Seeded time-indexed target trajectory',params:{target:'UE1',frames:'',frameInterval:'',sigmaVelocityX:'',sigmaVelocityY:''},ports:[output('sensor','Trajectory')]},
 {type:'isac-lidar-series',label:'ISAC LiDAR series',group:'Sensor & AI',initials:'ILS',description:'Synchronized synthetic point-cloud sequence',params:{range:35,noiseStd:.035},ports:[input('sensor','Trajectory'),output('sensor','LiDAR series')]},
 {type:'isac-radar-series',label:'ISAC Radar series',group:'Sensor & AI',initials:'IRS',description:'Synchronized ideal radar observations',params:{range:60,freqGHz:77},ports:[input('sensor','Trajectory'),output('sensor','Radar series')]},
 {type:'isac-codebook-evaluation',label:'ISAC coherent codebook analysis',group:'RF analysis & control',initials:'ICA',description:'Score synchronized sensing and coherent candidate beams',params:{sigmaCodebook:'',sigmaAzFov:'',sigmaElFov:''},ports:[input('sensor','RF + sensors'),output('sensor','Research result')]},
 {type:'multiuser-scene',label:'Connected Multiuser Geometry',group:'RF analysis & control',initials:'MUS',description:'Resolve wired AP, RIS and receiver set',params:{},ports:[input('sensor','Receiver metrics'),output('sensor','Geometry')]},
 {type:'multiuser-channel',label:'Multiuser Channel Audit',group:'RF analysis & control',initials:'MUC',description:'Multi-user channels, pilots, SINR and rate',params:{nazarSeed:42,nazarRicianK:10,nazarDownlinkDbm:20,nazarUplinkDbm:5,nazarNoiseDbm:-100,nazarPilotLength:15},ports:[input('sensor','Geometry'),output('sensor','Research result')]},
 {type:'multiuser-gnn',label:'Multiuser GNN Trainer',group:'Sensor & AI',initials:'MUG',description:'Location-aware learned complex precoding and ablation',params:{seed:42,gnn_antennas:8,gnn_elements:100,gnn_pilots:15,gnn_epochs:60,gnn_train_scenes:128,gnn_test_scenes:32,gnn_downlink_dbm:20,gnn_uplink_dbm:5,gnn_noise_dbm:-100,gnn_rician_k:10,gnn_location_noise_m:.25,gnn_position_jitter_m:12},ports:[input('sensor','Geometry'),output('sensor','Research result')]},
 {type:'research-dataset',label:'Research Dataset',group:'Sensor & AI',initials:'RDS',description:'Local measured or explicitly synthetic sequence input',params:{mode:'deepsense',zakeriSeed:42},ports:[output('sensor','Dataset')]},
 {type:'beam-ranking-model',label:'Beam Ranking Model',group:'Sensor & AI',initials:'BRM',description:'Current beam ranking or teacher/student distillation',params:{mode:'knn-current',zakeriSeed:42,zakeriEpochs:24,zakeriGeneratorSteps:100,zakeriSyntheticSamples:512},ports:[input('sensor','Dataset'),output('sensor','Research result')]},
 {type:'pedestrian-phase-model',label:'Pedestrian Phase Model',group:'Sensor & AI',initials:'PPM',description:'Held-out detection and fixed-panel phase evaluation',params:{},ports:[input('sensor','JRDB dataset'),input('rf','RIS route'),output('sensor','Research result')]},
 {type:'csi-policy',label:'CSI forecast evaluation',group:'RF analysis & control',initials:'CFE',description:'Held-out CSI decision and RF oracle comparison',params:{},ports:[input('ml','Prepared CSI'),input('control','Main prediction'),input('control','CSI-only prediction','control-baseline-in'),input('sensor','Raw CSI'),output('sensor','Research result')]}

];
export const catalog=(k:Kind)=>CATALOG.find(e=>e.type===k)!;
export const settings:Settings={engine:'lightris',seed:42,sweepAlgorithm:'coarse-fine',fov:60,step:10,pathAlgorithm:'dijkstra',environment:'indoor',scenario:1,frequencyGHz:5.8};
export function createComponent(type:Kind,name:string,x:number,y:number,dx:number,dy:number,overrides:Params={}):Component{return {id:name,type,name,x,y,z:0,dx,dy,params:{...catalog(type).params,...overrides}}}
export function makeLink(source:string,target:string,sourceHandle='rf-out',targetHandle='rf-in'):Link{return {id:crypto.randomUUID(),source,target,sourceHandle,targetHandle}}
export const blank=():Project=>({version:1,name:'Untitled project',nodes:[],edges:[],settings:{...settings}});
export function preset(key:string):Project{
 const p=blank();
 if(key==='iq-ris'){
 p.name='Baseband I/Q · 1-bit RIS';
 p.nodes=[
  {...createComponent('iq-tx','TX1',0,0,30,165),z:1},
  createComponent('iq-channel','PATH1',0,0,250,20),
  {...createComponent('iq-ris','RIS1',4,0,250,330),z:1},
  createComponent('iq-combine','SUM1',0,0,480,20),
  createComponent('iq-noise','NOISE1',0,0,700,20),
  {...createComponent('iq-rx','RX1',0,4,920,165),z:1}
 ];
 p.edges=[makeLink('TX1','PATH1','iq-out','iq-in'),makeLink('TX1','RIS1','iq-out','iq-in'),
  makeLink('PATH1','SUM1','iq-out','iq-in'),makeLink('RIS1','SUM1','iq-out','iq-in'),
  makeLink('SUM1','NOISE1','iq-out','iq-in'),makeLink('NOISE1','RX1','iq-out','iq-in'),
  makeLink('TX1','RX1','ref-out','ref-in')];
 }else if(key==='iq-ofdm'){
 p.name='Baseband I/Q · OFDM chain';
 p.nodes=[
  {...createComponent('iq-tx','TX1',0,0,30,170,{waveform:'ofdm-qpsk',powerDbm:-30}),z:1},
  createComponent('iq-gain','GAIN1',0,0,250,20),
  createComponent('iq-filter','FIR1',0,0,470,20),
  createComponent('iq-noise','NOISE1',0,0,690,20,{noiseDbm:-65}),
  {...createComponent('iq-rx','RX1',0,4,910,170),z:1}
 ];
 p.edges=[...p.nodes.slice(1).map((n,i)=>makeLink(p.nodes[i].id,n.id,'iq-out','iq-in')),makeLink('TX1','RX1','ref-out','ref-in')];
 }else if(key==='component-graph'){
 p.name='Component graph · RF steering';
 p.nodes=[
  createComponent('codebook','CB1',0,0,30,30,{startDeg:0,stopDeg:90,stepDeg:15}),
  createComponent('phase-controller','PH1',0,0,255,30,{mode:'codebook',beamIndex:4}),
  createComponent('ap','AP1',0,2,30,180),
  createComponent('ris','RIS1',5,2,475,180),
  createComponent('ue','UE1',8,8,700,180),
  createComponent('rf-metrics','MET1',0,0,925,180)
 ];
 p.edges=[makeLink('CB1','PH1','control-out','control-in'),makeLink('PH1','RIS1','control-out','control-in'),makeLink('AP1','RIS1'),makeLink('RIS1','UE1'),makeLink('UE1','MET1','sensor-out','sensor-in')];
 p.selection={ap:'AP1',ris:'RIS1',ue:'UE1'};
 }else if(key==='sensor-graph'){
 p.name='Component graph · LiDAR-assisted steering';
 p.nodes=[
  {...createComponent('human','Human1',8,8,30,0),z:0},
  {...createComponent('lidar','LID1',5,2,30,135,{association:'known-target',target:'Human1'}),z:1.2},
  {...createComponent('radar','RAD1',5,2,30,270,{target:'Human1'}),z:1.2},
  {...createComponent('camera','CAM1',5,2,30,405,{target:'Human1',yawDeg:60}),z:1.2},
  createComponent('features','FEAT1',0,0,255,135,{method:'none'}),
  createComponent('ml','ML1',0,0,480,135,{model:'geometric-lidar-prior'}),
  createComponent('controller','CTL1',0,0,705,135,{policy:'position-azimuth'}),
  createComponent('ap','AP1',0,2,480,350),
  createComponent('ris','RIS1',5,2,930,350),
  createComponent('ue','UE1',8,8,1155,350),
  createComponent('rf-metrics','MET1',0,0,1380,350)
 ];
 p.edges=[...['LID1','RAD1','CAM1'].map(n=>makeLink(n,'FEAT1','sensor-out','sensor-in')),makeLink('FEAT1','ML1','ml-out','ml-in'),makeLink('ML1','CTL1','control-out','control-in'),makeLink('CTL1','RIS1','control-out','control-in'),makeLink('AP1','RIS1'),makeLink('RIS1','UE1'),makeLink('UE1','MET1','sensor-out','sensor-in')];
 p.selection={ap:'AP1',ris:'RIS1',ue:'UE1'};
 }else if(key==='csi-dataset'){
 p.name='Temporal CSI forecasting & ML';
 p.settings={...p.settings,engine:'simris',frequencyGHz:28};
 const features=Array.from({length:4},(_,i)=>['lag'+i+'_ris1_re','lag'+i+'_ris1_im']).flat();
 p.nodes=[
  {...createComponent('ap','AP1',1,5,25,90,{freqGHz:28}),z:1.5},
  {...createComponent('ris','RIS1',6,2,250,90,{freqGHz:28,arraySize:4}),z:1.5},
  {...createComponent('ue','UE1',3,5,475,90),z:1.2},
  createComponent('dataset-generator','GEN1',0,0,25,310,{mode:'csi-time-series',samples:64}),
  createComponent('features','FEAT1',0,0,250,310),
  createComponent('ml-predictor','PRED1',0,0,475,310,{algorithm:'ridge',task:'regression',features:features.join(','),targets:'future_ris1_re,future_ris1_im',splitMode:'auto'}),
  createComponent('prediction-output','OUT1',0,0,700,310)
 ];
 p.edges=[makeLink('AP1','RIS1'),makeLink('RIS1','UE1'),makeLink('GEN1','FEAT1','sensor-out','sensor-in'),makeLink('FEAT1','PRED1','ml-out','ml-in'),makeLink('PRED1','OUT1','control-out','control-in')];
 p.selection={ap:'AP1',ris:'RIS1',ue:'UE1'};
 }else if(key==='canvas-dataset'){
 p.name='Canvas scenario generation & ML';
 p.nodes=[
  {...createComponent('ap','AP1',1,5,25,90),z:1.5},{...createComponent('ris','RIS1',6,2,245,10),z:1.5},
  {...createComponent('ris','RIS2',6,8,245,165),z:1.5},{...createComponent('ue','UE1',3,5,490,90),z:1.2},
  createComponent('dataset-generator','GEN1',0,0,25,350,{mode:'canvas',panelMode:'parallel',offsetXMin:-1,offsetXMax:1}),
  createComponent('features','FEAT1',0,0,250,350),
  createComponent('ml-predictor','PRED1',0,0,475,350,{algorithm:'random-forest',task:'classification',features:CANVAS_DATASET_FEATURES.join(','),targets:'best_ris_index'}),
  createComponent('prediction-output','OUT1',0,0,700,350)
 ];
 p.edges=[makeLink('AP1','RIS1'),makeLink('AP1','RIS2'),makeLink('RIS1','UE1'),makeLink('RIS2','UE1'),
  makeLink('GEN1','FEAT1','sensor-out','sensor-in'),makeLink('FEAT1','PRED1','ml-out','ml-in'),makeLink('PRED1','OUT1','control-out','control-in')];
 p.selection={ap:'AP1',ris:'RIS1',ue:'UE1'};
 }else if(key==='dataset-generator'){
 p.name='RF dataset generation & ML';
 p.nodes=[createComponent('dataset-generator','GEN1',0,0,25,110),createComponent('features','FEAT1',0,0,250,110),createComponent('ml-predictor','PRED1',0,0,475,110,{algorithm:'random-forest',task:'regression',features:DATASET_REGRESSION_FEATURES.join(','),targets:DATASET_REGRESSION_TARGET}),createComponent('prediction-output','OUT1',0,0,700,110)];
 p.edges=[makeLink('GEN1','FEAT1','sensor-out','sensor-in'),makeLink('FEAT1','PRED1','ml-out','ml-in'),makeLink('PRED1','OUT1','control-out','control-in')];
 }else if(key==='ml-beam'){
 p.name='ML beam regression · synthetic example';
 p.nodes=[createComponent('data-input','DATA1',0,0,20,80),createComponent('features','FEAT1',0,0,235,80),createComponent('ml-predictor','PRED1',0,0,450,80,{algorithm:'ridge',task:'regression',features:'measured_bearing_deg,range_m',targets:'azimuth_deg',groupColumn:'capture_group'}),createComponent('controller','CTL1',0,0,665,80,{policy:'predicted-azimuth',predictionRow:0,target:'azimuth_deg'}),createComponent('prediction-output','OUT1',0,0,665,-90),createComponent('ap','AP1',0,2,235,290),createComponent('ris','RIS1',5,2,665,290),createComponent('ue','UE1',8,8,880,290)];
 p.edges=[makeLink('DATA1','FEAT1','sensor-out','sensor-in'),makeLink('FEAT1','PRED1','ml-out','ml-in'),makeLink('PRED1','CTL1','control-out','control-in'),makeLink('PRED1','OUT1','control-out','control-in'),makeLink('CTL1','RIS1','control-out','control-in'),makeLink('AP1','RIS1'),makeLink('RIS1','UE1')];
 p.dataset=demoMLBeamDataset();
 }else if(key==='ml-predictor'){
 p.name='ML Predictor · synthetic example';
 p.nodes=[createComponent('data-input','DATA1',0,0,30,110),createComponent('features','FEAT1',0,0,245,110),createComponent('ml-predictor','PRED1',0,0,465,110,{groupColumn:'capture_group'}),createComponent('prediction-output','OUT1',0,0,685,110)];
 p.edges=[makeLink('DATA1','FEAT1','sensor-out','sensor-in'),makeLink('FEAT1','PRED1','ml-out','ml-in'),makeLink('PRED1','OUT1','control-out','control-in')];
 p.dataset=demoMLDataset();
 }else if(key==='cascade'){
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
export function linkDomain(p:Project,edge:Link):Domain|undefined{
 const n=p.nodes.find(node=>node.id===edge.source);return n?catalog(n.type).ports.find(port=>port.dir==='out'&&port.id===edge.sourceHandle)?.domain:undefined;
}
export function validConnection(p:Project,c:{source?:string|null;target?:string|null;sourceHandle?:string|null;targetHandle?:string|null},exclude?:string):boolean{
 if(!c.source||!c.target||c.source===c.target)return false;
 const a=p.nodes.find(n=>n.id===c.source), b=p.nodes.find(n=>n.id===c.target);
 if(!a||!b)return false;
 const out=catalog(a.type).ports.find(port=>port.id===c.sourceHandle&&port.dir==='out');
 const inp=catalog(b.type).ports.find(port=>port.id===c.targetHandle&&port.dir==='in');
 if(!out||!inp||out.domain!==inp.domain)return false;
 if(p.edges.some(e=>e.id!==exclude&&e.source===c.source&&e.target===c.target&&e.sourceHandle===c.sourceHandle&&e.targetHandle===c.targetHandle))return false;
 const multiple=(b.type==='iq-combine'&&inp.id==='iq-in')||(b.type==='ue'&&inp.id==='rf-in')||(b.type==='features'&&inp.id==='sensor-in')||(['rf-metrics','lidar-study-evaluation','isac-codebook-evaluation','multiuser-scene'].includes(b.type)&&inp.id==='sensor-in');
 if(!multiple&&p.edges.some(e=>e.id!==exclude&&e.target===c.target&&e.targetHandle===c.targetHandle))return false;
 // Only incoming control-delay edges break dependencies between ticks.
 // Validate every instantaneous path, even when importing edges in any order.
 if(b.type==='control-delay'&&inp.id==='control-in')return true;
 const visit=(id:string,seen:Set<string>):boolean=>{
  if(id===c.source)return true;
  if(seen.has(id))return false;
  seen.add(id);
  return p.edges.filter(e=>e.id!==exclude&&e.source===id&&!(e.targetHandle==='control-in'&&p.nodes.find(n=>n.id===e.target)?.type==='control-delay')).some(e=>visit(e.target,seen));
 };
 if(visit(c.target,new Set()))return false;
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
 if(v.dataset!==undefined){if(!v.dataset||typeof v.dataset!=='object'||Array.isArray(v.dataset)||!['waveflow-deepsense-v1','waveflow-jrdb-v1','waveflow-ml-v1'].includes(String(v.dataset.schema)))throw Error('Unsupported dataset schema.');project.dataset=isMLDataset(v.dataset)?parseMLDataset(v.dataset):v.dataset;}
 if(v.predictor_model!==undefined)project.predictor_model=parsePredictorArtifact(v.predictor_model);
 if(v.predictor_models!==undefined){
  if(!v.predictor_models||typeof v.predictor_models!=='object'||Array.isArray(v.predictor_models))throw Error('Predictor models must be an object keyed by predictor ID.');
  project.predictor_models=Object.fromEntries(Object.entries(v.predictor_models).map(([id,model])=>{if(!project.nodes.some(n=>n.id===id&&n.type==='ml-predictor'))throw Error('Per-node model must reference an existing ML Predictor.');return [id,parsePredictorArtifact(model)]}));
 }
 if(v.datasets!==undefined){
  if(!v.datasets||typeof v.datasets!=='object'||Array.isArray(v.datasets)||Object.keys(v.datasets).length>100)throw Error('Graph datasets must be an object with at most 100 entries.');
  project.datasets=Object.fromEntries(Object.entries(v.datasets).map(([key,data])=>{if(!key.trim()||key.length>128)throw Error('Invalid graph dataset key.');return [key,parseMLDataset(data)]}));
 }
 const edgeIds=new Set<string>();
 for(const e of v.edges){if(!e||typeof e.id!=='string'||edgeIds.has(e.id)||!validConnection(project,e))throw Error('Invalid or duplicate connection in project.');edgeIds.add(e.id);project.edges.push(e);}
 return project;
}


// Keep CSV local; infer finite decimal numeric cells, retaining e.g. capture IDs
// and class text. There are no formulas, dynamic expressions or remote paths.
const CSV_NUMBER=/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/;
const MAX_ML_ROWS=5000, MAX_ML_COLUMNS=64;
export function parseMLDataset(value:unknown):MLDataset{
 if(!value||typeof value!=='object'||Array.isArray(value))throw Error('Expected a tabular ML dataset.');
 const d=value as Partial<MLDataset>;
 if(d.schema!=='waveflow-ml-v1'||!Array.isArray(d.columns)||d.columns.length<1||d.columns.length>MAX_ML_COLUMNS||!Array.isArray(d.rows)||d.rows.length<1||d.rows.length>MAX_ML_ROWS)throw Error('ML datasets require 1–5000 rows and 1–64 columns.');
 const cols=d.columns;
 if(!cols.every(c=>typeof c==='string'&&c.trim()===c&&c.length>0&&!c.includes(','))||new Set(cols).size!==cols.length)throw Error('CSV column names must be non-empty, unique, and not contain commas.');
 if(!d.rows.every(row=>Array.isArray(row)&&row.length===cols.length&&row.every(cell=>typeof cell==='string'||typeof cell==='number'&&Number.isFinite(cell))))throw Error('Each row must contain a finite numeric or string value for every column.');
 return {...d,schema:'waveflow-ml-v1',columns:cols,rows:d.rows};
}
export function parseMLCSV(csv:string):MLDataset{
 const text=csv.replace(/^\uFEFF/,'');
 const records:string[][]=[];let row:string[]=[],field='',quoted=false,closed=false;
 const finishField=()=>{row.push(field);if(row.length>MAX_ML_COLUMNS)throw Error('CSV exceeds 64 columns.');field='';closed=false;};
 const finishRecord=()=>{finishField();if(row.some(c=>c.trim()!==''))records.push(row);row=[];if(records.length>MAX_ML_ROWS+1)throw Error('CSV exceeds 5000 data rows.');};
 for(let i=0;i<text.length;i++){
  const c=text[i];if(quoted){if(c==='"'){if(text[i+1]==='"'){field+='"';i++}else{quoted=false;closed=true}}else field+=c;continue;}
  if(c===','){finishField();continue;}
  if(c==='\n'||c==='\r'){if(c==='\r'&&text[i+1]==='\n')i++;finishRecord();continue;}
  if(closed)throw Error('Unexpected character after closing CSV quote.');
  if(c==='"'){if(field)throw Error('Unexpected quote in CSV field.');quoted=true;continue;}
  field+=c;
 }
 if(quoted)throw Error('Unclosed quoted CSV field.');
 if(row.length||field||closed)finishRecord();
 if(records.length<2)throw Error('CSV must include a header and at least one data row.');
 const columns=records[0].map(c=>c.trim());
 const rows=records.slice(1).map(r=>r.map(cell=>{const v=cell.trim();if(CSV_NUMBER.test(v)&&Number.isFinite(Number(v)))return Number(v);return v;}));
 return parseMLDataset({schema:'waveflow-ml-v1',columns,rows,source_kind:'user-supplied-csv'});
}
export function demoMLDataset():MLDataset{
 // Analytic synthetic toy; labels are azimuth sectors, not measured RF data.
 let state=42;const rand=()=>{state=(Math.imul(1664525,state)+1013904223)>>>0;return state/4294967296;};
 const rows:(number|string)[][]=[];
 for(let g=0;g<24;g++)for(let k=0;k<6;k++){
  const cls=k%3,az=-60+cls*60+(rand()-.5)*42,range=2+rand()*50;
  rows.push([Number(range.toFixed(5)),Number(az.toFixed(5)),cls,'capture-'+g]);
 }
 return {schema:'waveflow-ml-v1',columns:['range_m','azimuth_deg','beam_index','capture_group'],rows,source_kind:'synthetic-demo'};
}
export function demoMLBeamDataset():MLDataset{
 let state=155;const rand=()=>{state=(Math.imul(1664525,state)+1013904223)>>>0;return state/4294967296;};
 const rnd=(v:number)=>Number(v.toFixed(6)),rows:(number|string)[][]=[];
 for(let g=0;g<24;g++)for(let k=0;k<6;k++){
  const truth=g===0&&k===0?Math.atan2(6,3)*180/Math.PI:-65+rand()*140;
  const range=g===0&&k===0?Math.hypot(6,3):3+25*rand();
  const observation=truth+(rand()-.5)*4;
  rows.push([rnd(observation),rnd(range),rnd(truth),'capture-'+g]);
 }
 return {schema:'waveflow-ml-v1',columns:['measured_bearing_deg','range_m','azimuth_deg','capture_group'],rows,source_kind:'synthetic-demo'};
}
export function parsePredictorArtifact(value:unknown):PredictorArtifact{
 if(!value||typeof value!=='object'||Array.isArray(value))throw Error('Expected a standalone WaveFlow predictor JSON model.');
 const m=value as Partial<PredictorArtifact>;
 if(m.schema!=='waveflow-predictor-v1'||!ML_ALGORITHMS.includes(m.algorithm as MLAlgorithm)||!['classification','regression'].includes(String(m.task))||!Array.isArray(m.features)||!m.features.length||!Array.isArray(m.targets)||!m.targets.length||![...m.features,...m.targets].every(v=>typeof v==='string'&&v.trim()===v&&v&&!v.includes(','))||!m.preprocessing||!['standardize','minmax','none'].includes(m.preprocessing.method)||!m.parameters||typeof m.parameters!=='object')throw Error('Unsupported predictor model metadata or schema.');
 // Python validates all model dimensions and numeric parameters before execution.
 return m as PredictorArtifact;
}
