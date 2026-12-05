import React from 'react';
import {Download} from 'lucide-react';
import {Plot,type Datum} from './Charts';
import {saveFile} from './Research';

type ComplexSample={real:number;imag:number};
const record=(value:unknown):Record<string,unknown>|undefined=>value&&typeof value==='object'&&!Array.isArray(value)?value as Record<string,unknown>:undefined;
function complexSamples(value:unknown):ComplexSample[]|undefined{
 if(!Array.isArray(value)||!value.length)return undefined;
 if(!value.every(s=>s&&typeof s==='object'&&typeof s.real==='number'&&Number.isFinite(s.real)&&typeof s.imag==='number'&&Number.isFinite(s.imag)))return undefined;
 return value as ComplexSample[];
}
type IqFrame={samples:ComplexSample[];sampleRate:number;waveform:string};
function readIQFrame(value:unknown):IqFrame|undefined{
 const v=record(value);
 if(v?.schema!=='waveflow-iq-v1'||typeof v.sample_rate_hz!=='number'||!Number.isFinite(v.sample_rate_hz)||v.sample_rate_hz<=0)return undefined;
 const samples=complexSamples(v.samples);
 return samples?{samples,sampleRate:v.sample_rate_hz,waveform:String(v.waveform)}:undefined;
}
const MAX_POINTS=512;
export function iqArtifactDescription(kind:string,value:unknown):string|undefined{
 const frame=readIQFrame(value);
 if(frame)return frame.samples.length+' samples · '+frame.waveform.toUpperCase();
 if(kind==='iq-measurement'){
  const v=record(value),symbols=complexSamples(v?.equalized_symbols);
  if(symbols)return symbols.length+' equalized symbols';
 }
 return undefined;
}
function exportIQCSV(frame:IqFrame,base:string){
 const rows=frame.samples.map((s,i)=>[i,i/frame.sampleRate,s.real,s.imag].join(','));
 saveFile(base+'-iq.csv',['sample_index,time_s,i_sqrt_mw,q_sqrt_mw',...rows].join('\n')+'\n','text/csv;charset=utf-8');
}
// Calculate the plotted spectrum from the emitted time samples rather than
// the transmitted symbols or a model response. A bounded Hann-windowed,
// centered DFT preview is normalized to its own peak (not calibrated PSD).
function relativeSpectrum(samples:ComplexSample[],sampleRate:number):Datum[]{
 const n=samples.length;
 const windowed=samples.map((s,i)=>{
  const w=n>2?.5-.5*Math.cos(2*Math.PI*i/(n-1)):1;
  return {real:s.real*w,imag:s.imag*w};
 });
 const bins=Array.from({length:n},(_,j)=>{
  const k=j-Math.floor(n/2);
  let re=0,im=0;
  windowed.forEach((s,i)=>{
   const angle=-2*Math.PI*k*i/n,c=Math.cos(angle),q=Math.sin(angle);
   re+=s.real*c-s.imag*q;im+=s.real*q+s.imag*c;
  });
  return {x:k*sampleRate/n/1e6,power:re*re+im*im};
 });
 const peak=Math.max(...bins.map(v=>v.power));
 return peak>0?bins.map(v=>({x:v.x,y:v.power>0?Math.max(-120,10*Math.log10(v.power/peak)):-120})):[];
}
const scatterPoints=(samples:ComplexSample[]):Datum[]=>samples.slice(0,MAX_POINTS).map(s=>({x:s.real,y:s.imag}));
const scalarText=(value:unknown)=>typeof value==='number'&&Number.isFinite(value)?value.toPrecision(5):'—';
/** Read-only views of actual graph artifacts. Plotted subsets are identified; JSON and CSV retain all evidence. */
export function IQArtifact({kind,value,base}:{kind:string;value:unknown;base:string}){
 const frame=readIQFrame(value);
 if(frame){
  const preview=frame.samples.slice(0,MAX_POINTS);
  const spectrum=relativeSpectrum(preview,frame.sampleRate);
  const coordinate=(part:'real'|'imag'):Datum[]=>preview.map((s,i)=>({x:i*1e6/frame.sampleRate,y:s[part]}));
  return <div className="iq-artifact-view">
   <div className="research-plots">
    <div className="research-plot"><Plot data={coordinate('real')} title="I · complex envelope" xLabel="Time (µs)" yLabel="I (√mW)"/></div>
    <div className="research-plot"><Plot data={coordinate('imag')} title="Q · complex envelope" xLabel="Time (µs)" yLabel="Q (√mW)"/></div>
   </div>
   {spectrum.length>0?<div className="research-plot"><Plot title="Relative baseband spectrum" data={spectrum} xLabel="Baseband frequency (MHz)" yLabel="dB (peak = 0)"/></div>:<p>No nonzero spectral power in this window.</p>}
   <p>Spectrum: {preview.length}-sample {preview.length>2?'Hann-windowed':'rectangular-window'} DFT, relative to the preview peak; −120 dB display floor. Not a calibrated PSD or RF carrier spectrum.</p>
   <p>{preview.length} / {frame.samples.length} samples shown in order · {scalarText(frame.sampleRate/1e6)} MHz · complex baseband, not RF carrier oscillations.</p>
   <div className="graph-export-actions"><button className="research-button" onClick={()=>exportIQCSV(frame,base)}><Download size={13}/> Export I/Q CSV</button></div>
  </div>
 }
 if(kind!=='iq-measurement')return null;
 const v=record(value);
 const csi=complexSamples(v?.estimated_csi),equalized=complexSamples(v?.equalized_symbols),received=complexSamples(v?.received_symbols);
 if(!csi||!equalized||!received)return null;
 const isOfdm=v?.waveform==='ofdm-qpsk';
 return <div className="iq-artifact-view">
  <div className="research-metrics">
   <div><span>BER</span><b>{scalarText(v?.ber)}</b></div>
   <div><span>RMS EVM (%)</span><b>{typeof v?.evm_rms==='number'?scalarText(v.evm_rms*100):'—'}</b></div>
   <div><span>Power (dBm)</span><b>{scalarText(v?.received_power_dbm)}</b></div>
   <div><span>EVM SNR proxy (dB)</span><b>{scalarText(v?.evm_snr_db)}</b></div>
  </div>
  <div className="research-plots">
   <div className="research-plot"><Plot title="Received payload constellation" data={scatterPoints(received)} xLabel="I (√mW)" yLabel="Q (√mW)" scatter equalAxes/></div>
   <div className="research-plot"><Plot title="Equalized payload constellation" data={scatterPoints(equalized)} xLabel="In-phase" yLabel="Quadrature" scatter equalAxes/></div>
   <div className="research-plot"><Plot title="Pilot-estimated CSI magnitude" data={csi.map((h,i)=>({x:i,y:Math.hypot(h.real,h.imag)}))} xLabel={isOfdm?'Subcarrier index':'Channel index'} yLabel="|H|"/></div>
   <div className="research-plot"><Plot title="Pilot-estimated CSI phase" data={csi.map((h,i)=>({x:i,y:Math.atan2(h.imag,h.real)}))} xLabel={isOfdm?'Subcarrier index':'Channel index'} yLabel="Phase (rad)"/></div>
  </div>
  <p>Constellations show the first {Math.min(MAX_POINTS,equalized.length)} of {equalized.length} payload symbols. CSI plots include all {csi.length} estimated complex coefficient{csi.length===1?'':'s'}.</p>
  <p>{typeof v?.model_scope==='string'?v.model_scope:'Pilot-estimated CSI and received-frame measurements.'}</p>
 </div>;
}
