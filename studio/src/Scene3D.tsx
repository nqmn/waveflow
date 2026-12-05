import {useEffect,useRef,useState} from 'react';
import * as THREE from 'three';
import {OrbitControls} from 'three/addons/controls/OrbitControls.js';
import type {Component} from './model';
export default function Scene3D({nodes,dark,activePath}:{nodes:Component[],dark:boolean,activePath:string[]}){
 const ref=useRef<HTMLDivElement>(null);const [err,setErr]=useState('');
 useEffect(()=>{
 const el=ref.current;if(!el)return;let renderer:THREE.WebGLRenderer;
 try{renderer=new THREE.WebGLRenderer({antialias:true});}catch{setErr('WebGL unavailable. Use the 2D environment.');return}
 setErr('');renderer.setPixelRatio(Math.min(window.devicePixelRatio,2));el.appendChild(renderer.domElement);
 const scene=new THREE.Scene();scene.background=new THREE.Color(dark?'#0f202e':'#eaf0f5');const camera=new THREE.PerspectiveCamera(44,1,.1,1000);
 let minX=Math.min(0,...nodes.map(n=>n.x)),maxX=Math.max(10,...nodes.map(n=>n.x)),minY=Math.min(0,...nodes.map(n=>n.y)),maxY=Math.max(10,...nodes.map(n=>n.y));const cx=(minX+maxX)/2,cy=(minY+maxY)/2,span=Math.max(maxX-minX,maxY-minY,10);
 camera.position.set(cx+span*.9,span*.95,cy+span*1.15);const orbit=new OrbitControls(camera,renderer.domElement);orbit.target.set(cx,0,cy);orbit.enableDamping=true;
 scene.add(new THREE.HemisphereLight(0xffffff,0x64748b,2.3));const sun=new THREE.DirectionalLight(0xffffff,1.8);sun.position.set(10,20,8);scene.add(sun);
 const grid=new THREE.GridHelper(Math.ceil(span*2),Math.ceil(span*2),dark?0x557489:0x9cabb7,dark?0x324150:0xc0ccd6);grid.position.set(cx,0,cy);scene.add(grid);
 const maps:Record<string,THREE.Vector3>={};
 for(const n of nodes){if(!['ap','ris','ue','iq-tx','iq-ris','iq-rx','wall','human','lidar','camera','radar','lidar-study-source','isac-lidar-series','isac-radar-series'].includes(n.type))continue;let g:THREE.BufferGeometry;let color=0x198bae;let h=.8;let rot=0;let px=n.x,py=n.y;
 if(n.type==='wall'){const ex=Number(n.params.endX),ey=Number(n.params.endY);g=new THREE.BoxGeometry(Math.hypot(ex-n.x,ey-n.y),2.3,.12);px=(n.x+ex)/2;py=(n.y+ey)/2;h=1.15;rot=-Math.atan2(ey-n.y,ex-n.x);color=0x9ba8b5;}
 else if(n.type==='ris'||n.type==='iq-ris'){g=new THREE.BoxGeometry(.15,1.5,1.3);color=0x25aa94;h=.9;rot=-Number(n.params.normalAngle||0)*Math.PI/180;}
 else if(n.type==='human'){g=new THREE.CapsuleGeometry(.22,1.2);h=.8;color=0xe0a047;}
 else if(n.type==='ue'||n.type==='iq-rx'){g=new THREE.BoxGeometry(.22,.45,.1);h=.6;color=0xe2a241;}
 else {g=new THREE.CylinderGeometry(.18,.26,1.2,12);h=.6;color=n.type==='ap'?0x198bae:0xe2a241;}
 if(n.type.startsWith('iq-')){color=0xdf647e;h=0;}
 const m=new THREE.Mesh(g,new THREE.MeshStandardMaterial({color,roughness:.6}));m.position.set(px,h+n.z,py);m.rotation.y=rot;scene.add(m);maps[n.name]=new THREE.Vector3(n.x,h+n.z,n.y);
 const canvas=document.createElement('canvas');canvas.width=256;canvas.height=64;const ctx=canvas.getContext('2d')!;ctx.fillStyle=dark?'#ffffff':'#16364c';ctx.font='bold 26px sans-serif';ctx.textAlign='center';ctx.fillText(n.name,128,37);const texture=new THREE.CanvasTexture(canvas);const label=new THREE.Sprite(new THREE.SpriteMaterial({map:texture,transparent:true}));label.position.set(px,h+n.z+1,py);label.scale.set(2,.5,1);scene.add(label);
 }
 const points=activePath.map(k=>maps[k]).filter(Boolean);if(points.length>1)scene.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(points),new THREE.LineBasicMaterial({color:0x1aa99a})));
 const resize=()=>{let w=el.clientWidth,h=el.clientHeight;if(!w||!h)return;renderer.setSize(w,h);camera.aspect=w/h;camera.updateProjectionMatrix()};let observer=new ResizeObserver(resize);observer.observe(el);resize();let frame=0;const animate=()=>{orbit.update();renderer.render(scene,camera);frame=requestAnimationFrame(animate)};animate();
 return()=>{cancelAnimationFrame(frame);observer.disconnect();orbit.dispose();scene.traverse(o=>{if(o instanceof THREE.Mesh||o instanceof THREE.Line){o.geometry.dispose();if(o.material instanceof THREE.Material)o.material.dispose()}else if(o instanceof THREE.Sprite){o.material.map?.dispose();o.material.dispose()}});renderer.dispose();renderer.domElement.remove()};
 },[nodes,dark,activePath.join('|')]);
 return <div className="scene3d"><div className="scene3d-canvas" ref={ref}/>{err&&<div className="empty-state">{err}</div>}<div className="scene-overlay">3D scene · drag to orbit · scroll to zoom<br/>Geometry preview, not a full-wave field rendering</div></div>
}
