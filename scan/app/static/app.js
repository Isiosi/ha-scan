"use strict";
const ICON={
 cut:'<path d="M6 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6ZM6 21a3 3 0 1 0 0-6 3 3 0 0 0 0 6ZM8.5 7.5 20 18M8.5 16.5 20 6"/>',
 folder:'<path d="M3 6.5A1.5 1.5 0 0 1 4.500 5H9l2 2.500h8.500A1.500 1.500 0 0 1 21 9v8.500a1.500 1.500 0 0 1-1.500 1.500h-15A1.500 1.500 0 0 1 3 17.500Z"/>',
 crop:'<path d="M6 2v16h16M2 6h16v16"/>',check:'<path d="m5 12 5 5 9-10"/>',
 move:'<path d="M4 7h9M4 12h6M4 17h9M15 9l4 3-4 3M19 12h-6"/>',plus:'<path d="M6 3h8l4 4v14H6ZM12 10v6M9 13h6"/>',
 left:'<path d="m14 6-6 6 6 6"/>',right:'<path d="m10 6 6 6-6 6"/>',
 rotl:'<path d="M4 4v5h5M4.500 9A8 8 0 1 1 4 13"/>',rotr:'<path d="M20 4v5h-5M19.500 9A8 8 0 1 0 20 13"/>',
 tone:'<path d="M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18ZM12 3v18M12 7.500h7.500M12 12h9M12 16.500h7.500"/>',power:'<path d="M12 3v8M6.500 6.500a8 8 0 1 0 11 0"/>',sheet:'<path d="M7 11V3h10v8M4 11h16v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2ZM8 15.500h8"/>',
 scan:'<path d="M4 13h16v6H4ZM5 13 19 5M8 16h5"/>',inbox:'<path d="M4 13 6 5h12l2 8v6H4ZM4 13h5l1.500 2.500h3L15 13h5"/>',
 newfolder:'<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2ZM12 10.500v5M9.500 13h5"/>',down:'<path d="m9 6 6 6-6 6"/>',zoom:'<path d="M10.500 17a6.500 6.500 0 1 0 0-13 6.500 6.500 0 0 0 0 13ZM15.500 15.500 21 21M8 10.500h5M10.500 8v5"/>',
 file:'<path d="M6 3h8l4 4v14H6ZM14 3v4h4"/>',trash:'<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v5M14 11v5"/>'};
const icon=n=>`<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${ICON[n]}</svg>`;
const $=(s,r=document)=>r.querySelector(s);
const el=(tag,props={},...kids)=>{const e=document.createElement(tag);for(const[k,v]of Object.entries(props)){if(k==="html")e.innerHTML=v;else if(k.startsWith("aria-")||k==="type"||k==="for")e.setAttribute(k,v);else if(k==="class")e.className=v;else e[k]=v}e.append(...kids.filter(k=>k!=null));return e};
const plural=(n,a,b)=>`${n} ${n===1?a:b}`;
const esc=f=>f||"OneDrive";
const WIDE=matchMedia("(min-width:720px)"),SPLIT=matchMedia("(min-width:1000px)");
for(const q of[WIDE,SPLIT])q.addEventListener("change",()=>{if(mode==="name"&&form){save.now();const d=S.docs.find(x=>x.id===form.id);if(d)Object.assign(d,{name:form.input.value,folder:form.folder})}drawn="";$("#view").replaceChildren();if(S)draw()});
const scroller=()=>$(".scroll")||$("#view");

const sel=new Set();let bigPaint=null;
let S=null,mode="sort",current=null,drawn="",status=null,sys=null,look=null,dragging=false,timer=null;
const mem=(k,d)=>{try{return localStorage.getItem("scan-"+k)??d}catch{return d}};
const keep=(k,v)=>{try{localStorage.setItem("scan-"+k,v)}catch{}};
/* Zwei Abteile mit denselben Werkzeugen: neue Scans, und PDFs, die schon im Eingang liegen. */
let box="scan",inbox=null,goTo=null;
const inInbox=()=>box==="inbox",url=p=>inInbox()?p+(p.includes("?")?"&":"?")+"box=inbox":p;
const pref={mode:mem("mode","duplex"),twice:false};

class Gone extends Error{}
async function call(path,body){
  const at=box,r=await fetch(url(path),body===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
  let j=null;try{j=await r.json()}catch{}
  if(at!==box)throw new Gone();// Inzwischen das Abteil gewechselt
  if(!r.ok)throw new Error(j?.error||"Die Scan-App antwortet nicht.");
  return j;
}
let sticky=null;
function note(text,action,info){const n=$("#note");n.classList.toggle("on",!!text);n.classList.toggle("info",!!action||!!info);$("span",n).textContent=text||"";$("#noteBtn").textContent=action?action.label:"OK";$("#noteBtn").onclick=()=>{note();action?.run()};clearTimeout(sticky);if(action||info)sticky=setTimeout(note,7000)}
async function act(body,path="api/op"){try{S=await call(path,body);draw();if(busy()){clearTimeout(timer);timer=setTimeout(refresh,700)}return true}catch(e){if(e instanceof Gone)return false;note(e.message);refresh();return false}}

const busy=()=>S&&(S.scan.running||S.loading.length||S.docs.some(d=>d.filing)||Object.entries(S.pages).some(([k,p])=>!S.trash.includes(k)&&(p.ocr==="wait"||p.ocr==="run")));
let lost=false;
async function refresh(){
  clearTimeout(timer);
  try{S=await call("api/state");if(lost){lost=false;note()}if(S.scan.notice&&!S.scan.running){const n=S.docs.flatMap(d=>d.pages).length;note(S.scan.notice+(n?` ${plural(n,"Seite ist","Seiten sind")} da.`:""),null,true);S.scan.notice=null;call("api/scan/dismiss",{})}
    if(S.scan.error&&!S.scan.running){note(S.scan.error);S.scan.error=null;call("api/scan/dismiss",{})}if(!dragging)draw()}
  catch(e){if(e instanceof Gone)return;lost=true;note("Keine Verbindung zur Scan-App. Ich versuche es weiter.")}
  timer=setTimeout(refresh,busy()?1000:4000);
}
let misses=0,polling;
const pollSoon=()=>{clearTimeout(polling);polling=setTimeout(pollScanner,50)};
async function pollScanner(){
  if(S&&!inInbox()&&!S.scan.running&&!document.hidden){
    let s;try{s=await call("api/scanner")}catch(e){s={error:e.message}}
    // Eine einzelne verpasste Antwort heisst noch nicht, dass er aus ist.
    if(s.online){misses=0;if(s.name)keep("scanner",s.name);status={ok:true,name:s.name,capacity:s.capacity,paper:!/Empty|Jam|Mispick|Unknown/.test(s.adf),jam:/Jam|Mispick|HatchOpen/.test(s.adf),busy:s.state!=="Idle"}}
    else if(!status?.ok||++misses>1)status={ok:false,name:s.name||status?.name||mem("scanner",""),capacity:s.capacity||status?.capacity,text:s.error};
    paintStatus();
  }
  clearTimeout(polling);polling=setTimeout(pollScanner,$(".sensors")?2500:15000);
}
async function readSystem(){if(!document.hidden)try{sys=await call("api/system");if(S&&onStart()){drawn="";draw()}}catch{}setTimeout(readSystem,300000)}
let inboxTimer;
async function readInbox(){
  clearTimeout(inboxTimer);
  if(!document.hidden)try{inbox=await(await fetch("api/inbox")).json();if(S)draw()}catch{}
  inboxTimer=setTimeout(readInbox,inInbox()&&S&&onStart()?15000:90000);
}

/* Bilder behalten, damit beim Umordnen nichts flackert */
const pics=new Map();
function thumb(pid){const v=S.pages[pid].v,k=pid+"/"+v;if(!pics.has(k)){const i=new Image();i.alt="";i.draggable=false;i.src=url(`api/page/${pid}.jpg?size=thumb&v=${v}`);pics.set(k,i)}return pics.get(k)}

const onStart=()=>S&&(!S.docs.length&&!S.trash.length||inInbox()&&mode==="list");
function enter(where){
  if(where===box)return;if(mode==="name"&&form)save.now();
  box=where;S=null;mode=inInbox()?"list":"sort";current=look=goTo=null;drawn=stepKey="";sel.clear();note();$("#big").close();$("#bar").replaceChildren();$("#view").replaceChildren();
  drawSteps();refresh().then(()=>inInbox()?readInbox():pollSoon());
}
function draw(){
  // Eine eben geöffnete Datei gleich zeigen.
  while(goTo?.length){ // zum ersten geöffneten PDF springen, gescheiterte überspringen
    const n=goTo[0],d=S.docs.find(d=>d.original===n);
    if(S.loading.includes(n))break;
    if(d){goTo=null;mode="name";current=d.id;drawn="";break}
    if(!S.failed[n])break;
    goTo.shift();
  }
  drawSteps();
  for(const k of pics.keys())if(!S.pages[k.split("/")[0]])pics.delete(k);
  const empty=onStart();
  if(empty)mode=inInbox()?"list":"sort";
  const free=new Set(S.docs.filter(d=>!d.filing).flatMap(d=>d.pages));for(const p of sel)if(!free.has(p))sel.delete(p);
  $("#pick").classList.toggle("on",mode==="sort"&&sel.size>0);$("#pick strong").textContent=`${sel.size} ausgewählt`;
  if($("#big").open)empty?$("#big").close():bigPaint?.();
  if(mode==="name"&&!S.docs.some(d=>d.id===current)){
    const open=S.docs.find(d=>!d.filing);
    if(open)current=open.id;else if(S.docs.length)current=S.docs[0].id;else mode="sort";
  }
  if(empty)drawStart();else if(mode==="name")drawName();else drawSort();
}

/* Kopfzeile -------------------------------------------------------------- */
let stepKey="";
function drawSteps(){
  const start=!S||onStart(),at=start?0:mode==="name"?2:1,wait=!S||S.pair?.phase==="wait"||S.scan.running,count=inbox?.files?.length||0,key=[box,at,wait,!S?.docs.length,count].join("|");
  if(key===stepKey)return;stepKey=key;
  const part=(id,i,t,n)=>{const b=el("button",{html:icon(i),"aria-label":t+(n?`, ${plural(n,"Datei","Dateien")}`:""),onclick:()=>id===box?0:enter(id)},el("span",{textContent:t}),n?el("b",{textContent:n}):null);if(id===box)b.setAttribute("aria-current","page");return b};
  $("#parts").replaceChildren(part("scan","scan","Scannen"),part("inbox","inbox","Eingang",count));
  $("#top").classList.toggle("home",start);
  const go=[()=>{if(onStart())return;if(!inInbox())return more();if(mode==="name")save.now();mode="list";sel.clear();drawn="";draw();readInbox()},()=>{if(mode==="name")save.now();mode="sort";drawn="";draw()},()=>startNaming()];
  $("#steps").replaceChildren(...[inInbox()?"Liste":"Stapel","Ordnen","Benennen"].map((t,i)=>{const b=el("button",{textContent:t,onclick:go[i],disabled:i===1&&!S?.docs.length&&!S?.trash.length||i===2&&at!==2&&(wait||!S.docs.length)||i===0&&at>0&&S.scan.running});if(i===at)b.setAttribute("aria-current","step");return b}));
}
function startNaming(){mode="name";current=S.docs.find(d=>!d.filing)?.id;sel.clear();drawn="";draw()}

/* Start ------------------------------------------------------------------ */
// Ein Musterbrief, damit man sieht, was auf dem Glas liegt und ob Farbe erhalten bleibt.
const LETTER=(()=>{const line=(x,y,w)=>`M${x} ${y}h${w}`,text=(y,n)=>Array.from({length:n},(_,i)=>line(24,y+i*7,i===n-1?88:[160,152,158,149][i%4])).join("");
  return`<svg viewBox="0 0 210 297" aria-hidden="true"><circle cx="33" cy="27" r="9" fill="#d9482b"/><path d="M47 24h42M47 31h28" stroke="#33424a" stroke-width="3.4"/><path d="${line(128,50,48)}${line(128,57,40)}${line(128,64,44)}" stroke="#8b999d" stroke-width="2.2"/><path d="M24 88h74" stroke="#33424a" stroke-width="4"/><path d="${text(102,7)}" stroke="#a3b0b3" stroke-width="2.2"/><g><path d="M24 160h160v42H24z" fill="#eef3f2"/><path d="M34 196v-14h14v14zM58 196v-22h14v22z" fill="#2f6fb5"/><path d="M82 196v-28h14v28z" fill="#3f9a63"/><path d="M106 196v-18h14v18zM130 196v-31h14v31z" fill="#e7a52c"/><path d="M154 196v-24h14v24z" fill="#d9482b"/></g><path d="${text(214,4)}" stroke="#a3b0b3" stroke-width="2.2"/><path d="M24 262c8-16 12-14 9-3s8-12 12-9-3 12 4 8 9-10 13-5 9 1 18-4" fill="none" stroke="#2541c4" stroke-width="2"/></svg>`})();
const TILE={
 duplex:'<path class="p" d="M33 7h20v29H33z" transform="rotate(7 43 21)"/><path class="p" d="M8 8h20v29H8z"/><path class="l" d="M12 15h12M12 20h12M12 25h8M37 16l11 1M36 21l11 1M36 26l8 1"/><path class="a" d="M17 42c7 4 20 4 27-1m0 0-5 0m5 0-1 4"/>',
 simplex:'<path class="p" d="M20 5h20v29H20z"/><path class="l" d="M24 12h12M24 17h12M24 22h12M24 27h7"/><path class="a" d="M30 37v7m0 0-3-3m3 3 3-3"/>',
 platen:'<path class="g" d="M6 30h48v9H6z"/><path class="p" d="M16 24h24v6H16z"/><path class="a" d="M7 28 50 6"/><path class="l" d="M12 35h36"/>'};
function tiles(label,options,value,pick){
  return el("div",{class:"group",role:"group","aria-label":label},el("span",{textContent:label}),el("div",{class:"tiles"+(options.length===2?" two":"")},...options.map(([v,t,i])=>el("button",{type:"button",html:`<svg viewBox="0 0 60 46" aria-hidden="true">${TILE[i]}</svg>`,"aria-pressed":String(v===value),onclick:()=>pick(v)},el("span",{textContent:t})))));
}
const twoPass=()=>pref.mode==="duplex"&&pref.twice;
function scanBody(){return{source:pref.mode==="platen"?"platen":"feeder",duplex:pref.mode==="duplex",...(twoPass()?{side:"front"}:{})}}
function scanBacks(){note();act({source:"feeder",side:"back"},"api/scan")}
// Zwei Durchgänge gelten nur für einen Stapel, sonst bleibt die seltene Einstellung unbemerkt an.
async function startScan(){note();const b=scanBody();if(await act(b,"api/scan"))pref.twice=false}
let moreOpen=false;
function choices(redraw){
  const two=el("input",{type:"checkbox",checked:pref.twice,onchange:e=>{pref.twice=e.target.checked;if(pref.twice){pref.mode="duplex";keep("mode","duplex")}redraw()}});
  const d=el("details",{class:"more"},el("summary",{html:icon("down")},"Weitere Optionen"),el("label",{class:"opt"},two,el("span",{},"Beidseitig in zwei Durchgängen",el("small",{textContent:"Erst alle Vorderseiten, dann alle Rückseiten. Braucht es nur, wenn etwas bis ganz an den unteren Rand gedruckt ist."}))));
  d.open=moreOpen||pref.twice;d.ontoggle=()=>{moreOpen=d.open};
  return[tiles("Papier",[["duplex","Beidseitig","duplex"],["simplex","Einseitig","simplex"],["platen","Flachbett","platen"]],pref.mode,v=>{pref.mode=v;keep("mode",v);if(v!=="duplex")pref.twice=false;redraw()}),d];
}
const goButton=f=>{const b=el("button",{class:"main scan-go",textContent:scanLabel(),onclick:f});b.dataset.label=scanLabel();return b};
const scanLabel=()=>twoPass()?"Vorderseiten scannen":"Scannen";
function caption(){
  if(S.scan.running)return S.scan.cancelling?["Scan wird abgebrochen …","Der Scanner führt das aktuelle Blatt noch aus."]:["Scannt …","Gleich kommt die erste Seite."];
  if(!status)return["Scanner wird gesucht …",""];
  if(!status.ok)return status.text?["Scanner nicht erreichbar",status.text]:["Scanner einschalten","Er ist aus oder nicht im WLAN."];
  if(pref.mode==="platen")return["Seite aufs Glas legen","Mit der Schrift nach unten, dann den Deckel schliessen."];
  if(!status.paper)return["Papier in den Einzug legen",`Schrift nach oben${status.capacity?`, höchstens ${status.capacity} Blatt`:""}.`];
  return["Papier liegt bereit",pref.mode==="duplex"?"Jedes Blatt wird beidseitig gelesen.":"Nur die obere Seite wird gelesen."];
}
/* Zwei Anzeigen: Ist der Scanner an, liegt Papier im Einzug? */
function sensors(){
  const s=status,run=S.scan.running,one=(i,name,text,tone)=>el("div",{class:"sensor "+tone,html:icon(i)},el("span",{},el("small",{textContent:name}),el("b",{textContent:text})));
  return[one("power","Scanner",!s?"Wird gesucht …":!s.ok?"Aus":run?"Scannt":s.busy?"Beschäftigt":"An",!s?"":s.ok?"good":"bad"),
    one("sheet","Papiereinzug",!s||!s.ok?"Unbekannt":run?"In Arbeit":s.jam?"Papierstau":s.paper?"Papier liegt drin":"Leer",!s?.ok?"":s.jam?"bad":s.paper||run?"good":"none")];
}
function paintStatus(){
  const key=JSON.stringify([status,S.scan.running]);
  document.querySelectorAll(".sensors").forEach(b=>{if(b.dataset.k!==key){b.dataset.k=key;b.replaceChildren(...sensors())}});
  document.querySelectorAll(".scan-go").forEach(b=>{const off=!!status&&!status.ok;b.disabled=off;b.textContent=off?"Scanner ist aus":b.dataset.label});
  const dot=c=>{c.className="dot "+(!status?"":status.ok?"ok":"bad")};
  dot($("#device .dot"));$("#device span:last-child").replaceChildren(el("b",{textContent:status?.name||"Scanner"}),status?(status.ok?S.scan.running?" scannt":status.busy?" ist beschäftigt":" ist bereit":" antwortet nicht"):" wird gesucht");
  const m=$(".machine"),bed=$(".bed");if(!bed)return;
  if(m){$("h1",m).textContent=status?.name||"Scanner"}
  const ready=status?.ok&&(pref.mode==="platen"||status.paper),run=S.scan.running;
  bed.className=["bed",pref.mode,run?"scanning":ready?"ready":"nopaper",status&&!status.ok?"off":""].join(" ");
  const[a,b]=caption();$(".cap strong").textContent=a;$(".cap span").textContent=b;
}
const size=b=>b>=1e12?(b/1e12).toFixed(1).replace(".",",")+" TB":b>=1e9?Math.round(b/1e9)+" GB":b>=1e6?(b/1e6).toFixed(1).replace(".",",")+" MB":Math.max(1,Math.round(b/1e3))+" KB";
function when(t){
  const d=new Date(t),n=new Date(),day=x=>new Date(x.getFullYear(),x.getMonth(),x.getDate()),ago=Math.round((day(n)-day(d))/864e5),h=d.toLocaleTimeString("de-CH",{hour:"2-digit",minute:"2-digit"});
  return ago===0?`Heute, ${h}`:ago===1?`Gestern, ${h}`:d.toLocaleDateString("de-CH",{day:"numeric",month:"long",year:d.getFullYear()===n.getFullYear()?undefined:"numeric"});
}
function cancelButton(){return el("button",{textContent:"Abbrechen",disabled:S.scan.cancelling,onclick:()=>{S.scan.cancelling=true;draw();act({},"api/scan/cancel")}})}
/* Eingang: die Liste der PDFs, die noch niemand eingeordnet hat */
function openFiles(names,keepAsIs){
  const there=S.docs.find(d=>d.original===names[0]);
  if(there&&!keepAsIs){current=there.id;mode="name";drawn="";draw();names=names.slice(1);if(!names.length)return}else{goTo=[...names];for(const n of names)delete S.failed[n];if(mode==="name"&&!keepAsIs)save.now()}
  act({names,keep:!!keepAsIs},"api/inbox/open");
}
function drawList(){
  const files=inbox?.files,sig="list"+JSON.stringify([files,inbox?.error,S.docs.map(d=>[d.original,d.name,d.filing,d.error]),S.loading,S.failed,S.history,S.filed.length,WIDE.matches]);if(sig===drawn)return;drawn=sig;
  const top=$(".start")?.scrollTop||0,rest=(files||[]).filter(f=>!S.docs.some(d=>d.original===f.name)),open=(files||[]).length-rest.length;
  const all=el("button",{class:"main",disabled:!files?.length||!!S.loading.length,textContent:S.loading.length?`${plural(S.loading.length,"Datei wird","Dateien werden")} geöffnet …`:!files?.length?"Nichts zu tun":files.length===1?"Öffnen":`Alle ${files.length} durchgehen`,onclick:()=>openFiles(files.map(f=>f.name))});
  const row=f=>{
    const d=S.docs.find(x=>x.original===f.name),wait=S.loading.includes(f.name),bad=!d&&!wait&&S.failed[f.name];
    return el("li",{},el("button",{class:bad?"bad":"",disabled:wait||!!d?.filing,onclick:()=>openFiles([f.name]),html:wait?'<span class="spin"></span>':icon("file")},el("span",{},el("b",{textContent:f.name.replace(/\.pdf$/i,"")}),el("small",{textContent:bad||[when(f.time*1000),size(f.bytes)].join(", ")})),wait||d?el("i",{textContent:wait?"wird geöffnet":d.filing?"wird abgelegt":"offen"}):el("span",{html:icon("right")})));
  };
  const list=el("section",{class:"letters"},el("div",{},el("h1",{textContent:inbox?.folder||"Eingang"}),
    !files?el("p",{class:inbox?.error?"err":"busy",textContent:inbox?.error||"Der Eingang wird gelesen …"}):files.length?el("ul",{},...files.map(row)):el("p",{class:"none",textContent:"Hier liegen keine PDFs. Was die Bank oder sonst jemand schickt, kannst du in diesem Ordner sammeln und hier einordnen."})));
  const panel=el("section",{class:"panel"},el("div",{class:"machine"},el("h1",{textContent:!files?"Eingang":plural(files.length,"PDF","PDFs")+" im Eingang"}),el("p",{textContent:"Benennen und am richtigen Ort ablegen."})),WIDE.matches?all:null,filedList(),
    el("dl",{class:"facts"},...[["Digitale PDFs","Bleiben unverändert und werden nur umbenannt und verschoben."],["Scans ohne Text","Werden ausgerichtet und durchsuchbar gemacht."],...(inbox?.replaced_to?[["Originale",`Liegen danach in «${inbox.replaced_to}», falls die App das PDF neu schreiben musste.`]]:[])].map(([k,v])=>el("div",{},el("dt",{textContent:k}),el("dd",{textContent:v})))));
  $("#view").replaceChildren(el("div",{class:"start inbox"},list,panel));$(".start").scrollTop=top;
  const bar=$("#bar");bar.className=WIDE.matches?"":"go";bar.replaceChildren(...(WIDE.matches?[]:[all]));
}
function filedList(){
  const fresh=f=>S.filed.some(x=>x.name===f.name&&x.folder===f.folder);
  return S.history.length?el("section",{class:"filed"},el("h2",{textContent:"Zuletzt abgelegt"}),el("ul",{},...S.history.slice(0,WIDE.matches?6:4).map(f=>el("li",{class:fresh(f)?"new":"",html:icon(fresh(f)?"check":"file")},el("span",{},f.name.replace(/\.pdf$/,""),el("small",{textContent:esc(f.folder)}),el("small",{textContent:[f.time&&when(f.time),plural(f.pages,"Seite","Seiten"),f.bytes&&size(f.bytes)].filter(Boolean).join(", ")})))))):null;
}
function drawStart(){
  if(inInbox())return drawList();
  const run=S.scan.running,sig="start"+JSON.stringify([S.history,S.filed.length,pref,S.configured,sys,run,S.scan.cancelling,WIDE.matches]);if(sig===drawn)return;drawn=sig;
  const redraw=()=>{drawn="";draw()},keepTop=[$(".start")?.scrollTop||0,$(".panel")?.scrollTop||0];
  const go=goButton(startScan);
  let bed=$(".bed");// Bleibt stehen, damit das Blatt beim Umschalten weich wechselt.
  if(!bed)bed=el("section",{class:"bed","aria-live":"polite"},el("div",{class:"stack"},el("div",{class:"rule",html:'<i class="a5">A5</i><i class="a4">A4</i>'}),el("div",{class:"rule v"}),el("div",{class:"page back",html:LETTER}),el("div",{class:"page",html:LETTER},el("div",{class:"beam"}))),el("p",{class:"cap"},el("strong"),el("span")));
  const facts=[];
  if(sys){
    facts.push(["Ablage",sys.nas.ok?`NAS ist verbunden${sys.nas.free?`, ${size(sys.nas.free)} frei`:""}`:sys.nas.error]);
    if(sys.learned?.files)facts.push(["Vorschläge",`Gelernt aus ${sys.learned.files} Dateinamen`]);
    facts.push(["Qualität",`${sys.dpi} dpi, mit durchsuchbarem Text`],["Farbe","Wird für jede Seite erkannt, umschaltbar"]);
    if(sys.address)facts.push(["Scanner",sys.address]);
  }
  const panel=el("section",{class:"panel"},el("div",{class:"machine"},el("h1"),el("div",{class:"sensors",role:"status"})),...(run?[]:choices(redraw)),
    WIDE.matches?run?el("div",{class:"state",role:"status"},el("span",{class:"spin"}),el("span",{class:"grow",textContent:S.scan.cancelling?"Wird abgebrochen …":"Scannt …"}),cancelButton()):go:null,
    S.configured.nas?null:el("p",{class:"tip",textContent:"Zum Ablegen fehlen noch Angaben zum NAS. Trag sie in Home Assistant in der Konfiguration dieser App ein."}),
    filedList(),
    facts.length?el("dl",{class:"facts"},...facts.map(([k,v])=>el("div",{},el("dt",{textContent:k}),el("dd",{textContent:v})))):null);
  if(bed.isConnected)$(".panel").replaceWith(panel);else $("#view").replaceChildren(el("div",{class:"start"},bed,panel));
  $(".start").scrollTop=keepTop[0];panel.scrollTop=keepTop[1];
  const bar=$("#bar");bar.className=WIDE.matches?"":"go";
  bar.replaceChildren(...(WIDE.matches?[]:run?[el("div",{class:"state",role:"status"},el("span",{class:"spin"}),el("span",{textContent:S.scan.cancelling?"Wird abgebrochen …":"Scannt …"})),cancelButton()]:[go]));
  paintStatus();
}

/* Ordnen ----------------------------------------------------------------- */
const inOrder=set=>S.docs.flatMap(d=>d.pages).filter(p=>set.has(p));
function toggle(pid){sel.has(pid)?sel.delete(pid):sel.add(pid);drawn="";draw()}
async function withSel(body){const pages=inOrder(sel);if(await act({...body,pages})){return pages}}
async function remove(pages){
  if(!await act({op:"delete",pages}))return false;
  note(pages.length===1?"Seite gelöscht.":`${pages.length} Seiten gelöscht.`,{label:"Zurückholen",run:()=>act({op:"restore",pages})});return true;
}
function drawSort(){
  const sig="sort"+JSON.stringify([SPLIT.matches,S.docs.map(d=>[d.id,d.pages,d.name,d.filing,d.error,d.hint?.known&&d.hint.sender]),Object.entries(S.pages).map(([k,p])=>[k,p.v,p.blank,p.tidy,p.cut]),S.trash,S.scan,S.pair,[...sel]]);
  if(sig===drawn)return;drawn=sig;
  const docs=el("div",{class:"docs"+(sel.size?" picking":"")});
  const pair=S.pair,wait=pair?.phase==="wait"&&!S.scan.running;
  if(wait&&!sel.size)docs.append(el("section",{class:"pair"},el("div",{},el("strong",{textContent:"Jetzt die Rückseiten"}),`Nimm den ganzen Stapel (${plural(pair.fronts,"Blatt","Blätter")}) und leg ihn mit den Rückseiten nach oben wieder ein. Lass die Blätter in der Reihenfolge, wie sie herausgekommen sind.`),el("div",{class:"sensors",role:"status"})));
  else if(pair?.phase==="done"&&pair.flip&&!sel.size)docs.append(el("section",{class:"pair"},el("div",{},el("strong",{textContent:"Rückseiten sind einsortiert"}),"Passen Vorder- und Rückseiten nicht zusammen?"),el("button",{textContent:"Umkehren",onclick:()=>act({op:"pair_flip"})}),el("button",{class:"quiet",textContent:"Passt",onclick:()=>act({op:"pair_end"})})));
  const cuts=S.scan.running||sel.size?0:S.docs.flatMap(d=>d.pages).filter(p=>S.pages[p].cut).length;
  if(cuts)docs.append(el("section",{class:"pair warn"},el("div",{},el("strong",{textContent:cuts===1?"Auf einer Seite ist unten Text angeschnitten":`Auf ${cuts} Seiten ist unten Text angeschnitten`}),"Beidseitig liest der Scanner unten nicht ganz bis zum Rand. Vollständig geht es in zwei Durchgängen, zu finden unter «Weitere Optionen».")));
  if(S.docs.length&&!sel.size&&!wait&&mem("tip","1")==="1")docs.append(el("p",{class:"tip"},el("span",{textContent:SPLIT.matches?"Ein Klick zeigt die Seite rechts gross, Ziehen verschiebt sie. Mit dem Häkchen wählst du mehrere aus, mit der Schere trennst du Briefe.":"Antippen zeigt eine Seite gross. Halte sie gedrückt, um mehrere auszuwählen, oder zieh sie dann an einen anderen Platz. Mit der Schere trennst du Briefe."}),el("button",{class:"quiet",textContent:"Verstanden",onclick:()=>{keep("tip","0");drawn="";draw()}})));
  S.docs.forEach((d,i)=>{
    const grid=el("div",{class:"grid"});
    d.pages.forEach((pid,n)=>{
      const p=S.pages[pid],on=sel.has(pid);
      const t=el("button",{class:"thumb","aria-label":`Seite ${n+1}${p.blank?", leer":""}${on?", ausgewählt":""}`},thumb(pid),el("b",{textContent:n+1}),p.blank?el("i",{textContent:"leer"}):p.cut?el("i",{class:"warn",textContent:"angeschnitten"}):null);
      const cell=el("div",{class:"cell"+(p.blank?" blank":"")+(on?" picked":"")+(p.tidy?"":" raw")+(SPLIT.matches&&pid===look?" seen":"")},el("button",{class:"cut",html:icon("cut"),title:"Hier trennen","aria-label":`Vor Seite ${n+1} trennen`,disabled:d.filing,onclick:()=>act({op:"split",doc:d.id,index:n})}),t);
      cell.dataset.page=pid;cell.dataset.doc=d.id;
      if(d.filing)t.onclick=()=>show(pid);
      else{cell.append(el("button",{class:"mark",html:icon("check"),"aria-label":`Seite ${n+1} auswählen`,"aria-pressed":String(on),onclick:()=>toggle(pid)}));dragger(cell,t,()=>sel.size?toggle(pid):show(pid));if(p.blank)cell.append(el("button",{class:"kill",html:icon("trash"),title:"Leere Seite löschen","aria-label":`Leere Seite ${n+1} löschen`,onclick:()=>remove([pid])}))}
      grid.append(cell);
    });
    if(S.scan.running&&!S.scan.cancelling&&i===S.docs.length-1)grid.append(el("div",{class:"cell coming","aria-hidden":"true"},el("span",{class:"cut"}),el("div",{class:"thumb"},el("div",{class:"beam"}))));
    const all=d.pages.every(p=>sel.has(p));
    docs.append(el("section",{class:"doc"},el("header",{},el("h2",{},d.name||d.original?.replace(/\.pdf$/i,"")||`Brief ${i+1}`,el("small",{textContent:`${plural(d.pages.length,"Seite","Seiten")}${d.filing?", wird abgelegt …":!d.name&&d.hint?.known?`, vermutlich ${d.hint.sender}`:""}`})),
      d.filing?null:sel.size?el("button",{class:"quiet",textContent:all?"Keine":"Ganzer Brief",onclick:()=>{d.pages.forEach(p=>all?sel.delete(p):sel.add(p));draw()}}):i?el("button",{class:"quiet",textContent:"Mit oberem verbinden",onclick:()=>act({op:"merge",doc:d.id})}):null),grid));
  });
  if(S.trash.length&&!sel.size)docs.append(el("section",{},el("p",{class:"tip",textContent:"Gelöscht. Antippen holt eine Seite zurück."}),el("div",{class:"trash"},...S.trash.map(pid=>el("button",{class:"thumb","aria-label":"Seite zurückholen",onclick:()=>act({op:"restore",pages:[pid]})},thumb(pid))))));
  const all=S.docs.flatMap(d=>d.pages);if(!all.includes(look))look=all[0]??null;
  docs.querySelectorAll(".cell").forEach(c=>c.classList.toggle("seen",SPLIT.matches&&c.dataset.page===look));
  // Nur die Briefe neu zeichnen. Die grosse Ansicht behält so Zoom und Ausschnitt.
  if($(".split")){const sc=scroller(),top=sc.scrollTop;sc.replaceChildren(docs);sc.scrollTop=top}
  else $("#view").replaceChildren(el("div",{class:"split"},el("div",{class:"scroll"},docs),el("aside",{class:"look","aria-label":"Seite gross"},el("header"),el("div",{class:"pane"}))));
  paintLook();if($(".docs .sensors:empty")){paintStatus();pollSoon()}
  const bar=$("#bar"),blanks=S.docs.filter(d=>!d.filing).flatMap(d=>d.pages.filter(p=>S.pages[p].blank));
  bar.className=sel.size?"tools":"";
  if(sel.size){
    const grey=[...sel].every(p=>S.pages[p]?.grey),tool=(i,l,f,c)=>el("button",{class:c||"",html:icon(i),onclick:f},el("span",{textContent:l}));
    bar.replaceChildren(tool("rotr","Drehen",()=>withSel({op:"rotate",degrees:90})),tool("tone",grey?"Farbig":"S/W",()=>withSel({op:"grey",grey:!grey})),tool("move","Verschieben",moveTo),
      tool("plus","Neuer Brief",async()=>{if(await withSel({op:"extract"})){sel.clear();draw()}}),tool("trash","Löschen",async()=>{if(await remove(inOrder(sel))){sel.clear();draw()}},"danger"));
  }else if(S.scan.running){
    const c=S.scan.cancelling,ph=pair?.phase,so=!S.scan.count?"Gleich kommt die erste Seite":ph==="back"?`${S.scan.count} von ${plural(pair.fronts,"Seite","Seiten")}`:`${plural(S.scan.count,"Seite","Seiten")} bisher`;
    bar.replaceChildren(el("div",{class:"state",role:"status"},el("span",{class:"spin"}),el("span",{},c?"Scan wird abgebrochen …":ph==="front"?"Scannt Vorderseiten …":ph==="back"?"Scannt Rückseiten …":"Scannt …",el("small",{textContent:c?"Der Scanner führt das aktuelle Blatt noch aus.":so}))),
      cancelButton());
  }else if(wait)bar.replaceChildren(
    el("button",{class:"quiet",textContent:"Ohne Rückseiten",onclick:()=>act({op:"pair_end"})}),el("span",{class:"grow"}),
    el("button",{class:"main",textContent:pair.backs?"Nochmals scannen":"Rückseiten scannen",onclick:scanBacks}));
  else bar.replaceChildren(
    inInbox()?el("button",{textContent:"Alle schliessen",title:"Die Dateien bleiben unverändert im Eingang",disabled:!!S.loading.length,onclick:()=>act({op:"discard"})}):el("button",{textContent:"Weitere Seiten",onclick:more}),el("span",{class:"grow"}),
    ...(blanks.length>1||blanks.length&&WIDE.matches?[el("button",{textContent:blanks.length===1?"Leere Seite löschen":`${blanks.length} leere löschen`,onclick:()=>act({op:"delete",pages:blanks})})]:[]),
    el("button",{class:"main",textContent:"Benennen",disabled:!S.docs.length,onclick:startNaming}));
}
$("#pickEnd").onclick=()=>{sel.clear();draw()};
$("#pickAll").onclick=()=>{S.docs.filter(d=>!d.filing).forEach(d=>d.pages.forEach(p=>sel.add(p)));draw()};
function moveTo(){
  const d=el("dialog",{},el("header",{},el("h2",{textContent:sel.size===1?"Seite verschieben":`${sel.size} Seiten verschieben`}),el("button",{class:"quiet",textContent:"Abbrechen",onclick:()=>d.close()})));
  const go=async body=>{d.close();if(await withSel(body)){sel.clear();draw()}};
  d.append(el("div",{class:"pickdoc"},...S.docs.filter(x=>!x.filing).map(x=>el("button",{textContent:`Ans Ende von «${x.name||"Brief "+(S.docs.indexOf(x)+1)}» (${plural(x.pages.length,"Seite","Seiten")})`,onclick:()=>go({op:"move",doc:x.id})})),el("button",{textContent:"In einen neuen Brief",onclick:()=>go({op:"extract"})})));
  document.body.append(d);d.onclose=()=>d.remove();d.showModal();
}
function more(){
  const d=el("dialog",{},el("header",{},el("h2",{textContent:"Weitere Seiten scannen"}),el("button",{class:"quiet",textContent:"Schliessen",onclick:()=>d.close()})));
  let sure=false;
  const body=el("div",{class:"setup"}),fill=()=>{
    const kill=el("button",{class:"danger",textContent:"Ganzen Stapel verwerfen"});
    kill.onclick=()=>{if(!sure){sure=true;kill.textContent="Wirklich alle Seiten löschen?";return}d.close();act({op:"discard"})};
    body.replaceChildren(el("div",{class:"sensors",role:"status"}),...choices(fill),goButton(()=>{d.close();mode="sort";startScan()}),kill);if(d.open)paintStatus()};
  fill();d.append(body);document.body.append(d);d.onclose=()=>d.remove();d.showModal();paintStatus();pollSoon();
}

/* Gedrückt halten wählt aus. Wer dabei weiterzieht, verschiebt. Die Maus zieht sofort. */
let quiet=0; // Der Browser schickt nach dem Loslassen noch einen Klick hinterher.
function dragger(cell,handle,tap){
  const me=cell.dataset.page;let hold,start,ghost,target,held=false,moved=false,moving;
  const clear=()=>document.querySelectorAll(".before,.after").forEach(e=>e.classList.remove("before","after"));
  const begin=e=>{
    dragging=true;moving=sel.has(me)?new Set(sel):new Set([me]);
    document.querySelectorAll(".cell").forEach(c=>moving.has(c.dataset.page)&&c.classList.add("drag"));
    ghost=el("div",{id:"ghost"},$("img",cell).cloneNode(),moving.size>1?el("b",{textContent:moving.size}):null);ghost.style.width=handle.offsetWidth+"px";document.body.append(ghost);place(e);
  };
  const place=e=>{
    ghost.style.left=e.clientX+"px";ghost.style.top=e.clientY+"px";clear();target=null;let best=1e9;
    for(const c of document.querySelectorAll(".cell")){if(moving.has(c.dataset.page))continue;const r=$(".thumb",c).getBoundingClientRect(),cx=r.left+r.width/2,cy=r.top+r.height/2,dy=Math.max(0,Math.abs(e.clientY-cy)-r.height/2),dist=Math.hypot(e.clientX-cx,dy*3);if(dist<best){best=dist;target={c,after:e.clientX>cx}}}
    if(target)target.c.classList.add(target.after?"after":"before");
    const v=scroller(),b=v.getBoundingClientRect();if(e.clientY<b.top+60)v.scrollTop-=14;else if(e.clientY>b.bottom-60)v.scrollTop+=14;
  };
  const end=drop=>{
    clearTimeout(hold);window.removeEventListener("pointermove",move);window.removeEventListener("pointerup",up);window.removeEventListener("pointercancel",cancel);
    start=null;const was=held;held=false;if(was||ghost)quiet=Date.now()+350;
    if(!ghost){if(was){dragging=false;drop?toggleOn():draw()}return}
    ghost.remove();ghost=null;clear();document.querySelectorAll(".drag").forEach(c=>c.classList.remove("drag"));cell.classList.remove("picked");dragging=false;drawn="";
    const d=drop&&target&&S.docs.find(x=>x.id===target.c.dataset.doc);if(!d){draw();return}
    const rest=d.pages.filter(p=>!moving.has(p)),index=rest.indexOf(target.c.dataset.page)+(target.after?1:0);
    act({op:"move",pages:inOrder(moving),doc:d.id,index}).then(()=>{if(sel.size){sel.clear();draw()}});
  };
  const toggleOn=()=>{sel.add(me);drawn="";draw()};
  const move=e=>{
    if(!start||e.pointerId!==start.id)return;
    if(ghost){place(e);return}
    if(Math.hypot(e.clientX-start.x,e.clientY-start.y)>8){moved=true;if(e.pointerType==="mouse"||held)begin(e);else end(false)}
  };
  const up=e=>{if(start&&e.pointerId===start.id)end(true)},cancel=()=>end(false);
  handle.addEventListener("pointerdown",e=>{
    if(e.button)return;moved=false;start={id:e.pointerId,x:e.clientX,y:e.clientY};
    hold=setTimeout(()=>{held=moved=true;dragging=true;cell.classList.add("picked");navigator.vibrate?.(12)},e.pointerType==="mouse"?500:320);
    window.addEventListener("pointermove",move);window.addEventListener("pointerup",up);window.addEventListener("pointercancel",cancel);
  });
  handle.addEventListener("touchmove",e=>{if(held||ghost)e.preventDefault()},{passive:false});
  handle.addEventListener("contextmenu",e=>e.preventDefault());
  handle.addEventListener("click",()=>{if(!moved&&Date.now()>quiet)tap();moved=false});
}

/* Betrachter mit Zoom ---------------------------------------------------- */
function viewer(pids,z=1){
  const sheet=el("div",{class:"sheet"}),box=el("div",{class:"viewer",tabIndex:0});
  const fill=()=>sheet.replaceChildren(...pids.map((pid,i)=>{const p=S.pages[pid],im=new Image(p.w,p.h);im.loading="lazy";im.alt=`Seite ${i+1}`;im.src=url(`api/page/${pid}.jpg?v=${p.v}`);return im}));
  const zoom=(n,x,y)=>{n=Math.min(5,Math.max(1,n));const r=box.getBoundingClientRect();x=(x??r.left+r.width/2)-r.left;y=(y??r.top+r.height/2)-r.top;const f=n/z,sx=(box.scrollLeft+x)*f-x,sy=(box.scrollTop+y)*f-y;box.zoom=z=n;sheet.style.width=z*100+"%";box.scrollLeft=sx;box.scrollTop=sy};
  let pinch=null,last=0;
  box.addEventListener("touchstart",e=>{if(e.touches.length===2)pinch={d:dist(e),z}},{passive:true});
  box.addEventListener("touchmove",e=>{if(pinch&&e.touches.length===2){e.preventDefault();zoom(pinch.z*dist(e)/pinch.d,(e.touches[0].clientX+e.touches[1].clientX)/2,(e.touches[0].clientY+e.touches[1].clientY)/2)}},{passive:false});
  box.addEventListener("touchend",e=>{if(pinch){if(!e.touches.length)pinch=null;return}const t=e.changedTouches[0],now=Date.now();if(now-last<300){zoom(z>1.1?1:2.4,t.clientX,t.clientY);last=0}else last=now});
  box.addEventListener("wheel",e=>{if(e.ctrlKey||e.metaKey){e.preventDefault();zoom(z*Math.exp(-e.deltaY/200),e.clientX,e.clientY)}},{passive:false});
  const dist=e=>Math.hypot(e.touches[0].clientX-e.touches[1].clientX,e.touches[0].clientY-e.touches[1].clientY);
  box.append(sheet);box.zoom=z;sheet.style.width=z*100+"%";fill();
  // Farbe oder Schwarz-weiss: gilt für alle Seiten, die hier zu sehen sind.
  const all=pids.map(p=>S.pages[p]),can=all.every(p=>p?.tidy&&!p.digital)&&!S.docs.find(d=>d.pages.includes(pids[0]))?.filing;
  const pick=(t,grey)=>el("button",{type:"button",textContent:t,"aria-pressed":String(all.every(p=>p.grey===grey)),onclick:()=>{if(!all.every(p=>p.grey===grey))act({op:"grey",pages:pids,grey})}});
  return[box,...(can?[el("div",{class:"tone",role:"group","aria-label":pids.length>1?"Farbe im ganzen Brief":"Farbe dieser Seite"},pick("Farbe",false),pick("Schwarz-weiss",true))]:[]),el("div",{class:"zoom"},el("button",{type:"button",textContent:"−","aria-label":"Kleiner",onclick:()=>zoom(z/1.5)}),el("button",{type:"button",textContent:"+","aria-label":"Grösser",onclick:()=>zoom(z*1.5)}))];
}
/* Dieselbe Seite in neuer Fassung behält Zoom und Ausschnitt. */
function putViewer(box,pids){
  const old=$(".viewer",box),same=old&&box.dataset.of===pids.join(),at=same&&[old.scrollTop,old.scrollLeft],n=viewer(pids,same?old.zoom:1);
  box.dataset.of=pids.join();box.replaceChildren(...n);if(at){n[0].scrollTop=at[0];n[0].scrollLeft=at[1]}
}
const allPages=()=>S.docs.flatMap(d=>d.pages);
const title=(d,pid)=>{const p=S.pages[pid];return`Seite ${d.pages.indexOf(pid)+1} von ${d.pages.length}${p.blank?", leer":""}${p.tidy?"":", wird ausgerichtet …"}`};
/* Blättern, drehen, zuschneiden, löschen: einmal für den Dialog, einmal für die Spalte rechts. */
function pageTools(pid,d,go,gone){
  const all=allPages(),at=all.indexOf(pid),p=S.pages[pid],b=(i,l,f,off)=>el("button",{html:icon(i),title:l,"aria-label":l,disabled:!!off,onclick:f});
  return[b("left","Vorherige Seite",()=>go(all[at-1]),!at),b("rotr","Nach rechts drehen",()=>act({op:"rotate",pages:[pid],degrees:90}),d.filing),
    b("crop",p.crop?"Ausrichten und zuschneiden":"Digitale Seiten muss man nicht ausrichten",()=>openEdit(pid),d.filing||!p.tidy||!p.crop),
    b("trash","Seite löschen",async()=>{const next=all[at+1]||all[at-1];if(await remove([pid]))next?go(next):gone?.()},d.filing),
    b("right","Nächste Seite",()=>go(all[at+1]),at===all.length-1)];
}
function openBig(pid){
  const dlg=$("#big");let shown="",tools="";
  const paint=bigPaint=()=>{
    const d=S.docs.find(x=>x.pages.includes(pid));if(!d){const left=allPages();if(!left.length){dlg.close();return}return}
    $("h2",dlg).textContent=title(d,pid);const p=S.pages[pid];
    if(shown!==pid+p.v+p.tidy){shown=pid+p.v+p.tidy;putViewer($(".pane",dlg),[pid])}
    const all=allPages(),key=JSON.stringify([pid,all.indexOf(pid),all.length,d.filing,p.tidy]);if(key===tools)return;tools=key;
    $("footer",dlg).replaceChildren(...pageTools(pid,d,n=>{pid=n;paint()},()=>dlg.close()));
  };
  paint();if(!dlg.open)dlg.showModal();
}
/* Auf breiten Bildschirmen steht die Seite gleich daneben. */
const show=pid=>{if(!SPLIT.matches){openBig(pid);return}look=pid;paintLook(true)};
function paintLook(scroll){
  const box=$(".look");if(!box||!SPLIT.matches)return;
  document.querySelectorAll(".cell[data-page]").forEach(c=>{const on=c.dataset.page===look;c.classList.toggle("seen",on);if(on&&scroll)c.scrollIntoView({block:"nearest"})});
  const d=S.docs.find(x=>x.pages.includes(look));
  if(!d){box.dataset.k="";$("header",box).replaceChildren();$(".pane",box).replaceChildren();return}
  const p=S.pages[look],all=allPages(),k=JSON.stringify([look,p.v,p.tidy,p.blank,d.pages.length,d.pages.indexOf(look),all.indexOf(look),all.length,d.filing,S.docs.length]);if(box.dataset.k===k)return;box.dataset.k=k;
  $("header",box).replaceChildren(el("h2",{textContent:(S.docs.length>1?`Brief ${S.docs.indexOf(d)+1}, `:"")+title(d,look)}),...pageTools(look,d,n=>{look=n;paintLook(true)}));
  if(box.dataset.v!==look+p.v+p.tidy){box.dataset.v=look+p.v+p.tidy;putViewer($(".pane",box),[look])}
}
document.addEventListener("keydown",e=>{
  if(!S||mode!=="sort"||onStart()||document.querySelector("dialog[open]")||/^(INPUT|TEXTAREA)$/.test(e.target.tagName)||e.metaKey||e.ctrlKey||e.altKey)return;
  const all=allPages(),at=all.indexOf(look),k=e.key;
  if(k==="Escape"&&sel.size){sel.clear();draw()}
  else if((k==="Delete"||k==="Backspace")&&(sel.size||SPLIT.matches&&at>=0)){const gone=sel.size?inOrder(sel):[look],next=all.slice(at+1).find(p=>!gone.includes(p))||all.slice(0,Math.max(at,0)).reverse().find(p=>!gone.includes(p));if(gone.some(p=>S.docs.find(d=>d.pages.includes(p))?.filing))return;remove(gone).then(ok=>{if(ok){if(next)look=next;sel.clear();drawn="";draw()}})}
  else if(SPLIT.matches&&(k==="ArrowRight"||k==="ArrowLeft")){const n=all[at+(k==="ArrowRight"?1:-1)];if(n){look=n;paintLook(true)}}
  else return;
  e.preventDefault();
});

/* Von Hand ausrichten und zuschneiden: alles in Anteilen des Originals */
function openEdit(pid){
  const dlg=$("#edit"),stage=$(".stage",dlg),p=S.pages[pid];
  let angle=p.geo.angle,crop=[...p.geo.crop],box;
  const im=new Image();im.alt="";im.draggable=false;im.src=url(`api/page/${pid}.jpg?size=raw&v=${p.v}`);
  const sheet=el("div",{class:"sheet"},im),rect=el("div",{class:"crop"});
  const out=el("output"),range=el("input",{type:"range","aria-label":"Winkel"});range.min=-10;range.max=10;range.step=.1;
  const setAngle=v=>{angle=Math.round(Math.max(-10,Math.min(10,v))*100)/100;range.value=angle;out.textContent=angle.toFixed(1)+"°";im.style.transform=`rotate(${angle}deg)`};
  const show=()=>{const[x0,y0,x1,y1]=crop;Object.assign(rect.style,{left:box.x+x0*box.w+"px",top:box.y+y0*box.h+"px",width:(x1-x0)*box.w+"px",height:(y1-y0)*box.h+"px"})};
  const fit=()=>{if(!im.naturalWidth)return;const W=stage.clientWidth-52,H=stage.clientHeight-52,k=Math.min(W/im.naturalWidth,H/im.naturalHeight),w=im.naturalWidth*k,h=im.naturalHeight*k;box={x:26+(W-w)/2,y:26+(H-h)/2,w,h};Object.assign(sheet.style,{left:box.x+"px",top:box.y+"px",width:w+"px",height:h+"px"});show()};
  for(const[i,x,y]of[["nw",0,0],["n",50,0],["ne",100,0],["e",100,50],["se",100,100],["s",50,100],["sw",0,100],["w",0,50]]){const h=el("span",{class:"h"});h.dataset.h=i;h.style.left=x+"%";h.style.top=y+"%";h.style.cursor=i+"-resize";rect.append(h)}
  // Sonst hält der Browser ein schnelles Loslassen für Schwung und verschluckt den nächsten Tipp.
  rect.addEventListener("touchstart",e=>e.preventDefault(),{passive:false});
  rect.onpointerdown=e=>{
    e.preventDefault();rect.setPointerCapture(e.pointerId);const k=e.target.dataset.h||"all",sx=e.clientX,sy=e.clientY,c=[...crop],lo=-.02,hi=1.02,min=.05;
    rect.onpointermove=m=>{let dx=(m.clientX-sx)/box.w,dy=(m.clientY-sy)/box.h;
      if(k==="all"){dx=Math.max(lo-c[0],Math.min(hi-c[2],dx));dy=Math.max(lo-c[1],Math.min(hi-c[3],dy));crop=[c[0]+dx,c[1]+dy,c[2]+dx,c[3]+dy]}
      else{if(k.includes("w"))crop[0]=Math.max(lo,Math.min(c[2]-min,c[0]+dx));if(k.includes("e"))crop[2]=Math.min(hi,Math.max(c[0]+min,c[2]+dx));if(k.includes("n"))crop[1]=Math.max(lo,Math.min(c[3]-min,c[1]+dy));if(k.includes("s"))crop[3]=Math.min(hi,Math.max(c[1]+min,c[3]+dy))}
      show()};
    rect.onpointerup=rect.onpointercancel=()=>{rect.onpointermove=null};
  };
  const clean=el("input",{type:"checkbox",checked:p.clean});
  const send=async geo=>{if(await act({op:"adjust",page:pid,geo,clean:clean.checked}))dlg.close()};
  range.oninput=()=>setAngle(+range.value);
  $(".ctl",dlg).replaceChildren(
    el("div",{class:"ang"},el("button",{textContent:"−","aria-label":"Etwas nach links drehen",onclick:()=>setAngle(angle-.1)}),range,el("button",{textContent:"+","aria-label":"Etwas nach rechts drehen",onclick:()=>setAngle(angle+.1)}),out),
    el("label",{class:"opt"},clean,"Papier aufhellen"),
    el("div",{class:"row"},el("button",{textContent:"Automatisch",onclick:()=>send(null)}),el("button",{textContent:"Ganz",title:"Ganze Seite",onclick:()=>{crop=[0,0,1,1];show()}}),el("button",{class:"main grow",textContent:"Übernehmen",onclick:()=>send({angle,crop})})));
  stage.replaceChildren(sheet,rect);setAngle(angle);dlg.showModal();im.onload=fit;window.addEventListener("resize",fit);dlg.onclose=()=>{window.removeEventListener("resize",fit);stage.replaceChildren()};
}
$("#eClose").onclick=()=>$("#edit").close();
$("#bClose").onclick=()=>$("#big").close();$("#big").onclose=()=>{bigPaint=null;$("#big .pane").replaceChildren()};

/* Bildschirmtastatur: Die App nimmt genau den Platz ein, der darüber sichtbar bleibt.
   In Home Assistant steckt sie in einem Rahmen, darum zählt das Fenster aussen. */
const NARROW=matchMedia("(max-width:859px)"),COARSE=matchMedia("(pointer:coarse)"),kb={on:false,open:false,full:0,wide:0};
const outer=(()=>{try{return window.parent.visualViewport?window.parent:window}catch{return window}})();
function fit(){
  const vv=outer.visualViewport,frame=outer!==window&&window.frameElement?.getBoundingClientRect(),top=frame?frame.top:0;
  const from=Math.max(0,vv.offsetTop-top),to=Math.min(frame?frame.height:outer.innerHeight,vv.offsetTop+vv.height-top),seen=to-from,body=document.body;
  if(vv.scale>1.05)return;
  if(kb.wide!==innerWidth){kb.wide=innerWidth;kb.full=0}
  kb.full=Math.max(kb.full,seen);
  const open=seen<kb.full-120;
  // Die Zurück-Taste schliesst die Tastatur, ohne das Feld zu verlassen.
  if(kb.open&&!open&&kb.on){kb.open=false;form?.input.blur();return}
  kb.open=open;if(open)body.classList.remove("above");
  body.style.height=open?seen+"px":"";body.style.marginTop=open&&from?from+"px":"";
  body.classList.toggle("typing",kb.on);
}
for(const t of["resize","scroll"])outer.visualViewport.addEventListener(t,fit);
addEventListener("resize",fit);

/* Benennen --------------------------------------------------------------- */
let form=null;
const labelled=t=>{const e=el("div",{class:"chips"});e.dataset.label=t;return e};
const folderOf=d=>d.folder??d.hint?.folders[0]??(inInbox()?null:S.default_folder);
function drawName(){
  const d=S.docs.find(x=>x.id===current),sig="name"+current,pics=JSON.stringify(d.pages.map(p=>[p,S.pages[p].v,S.pages[p].tidy]));
  // Die Seiten können sich noch ändern, während schon getippt wird. Das Feld bleibt dann stehen.
  if(sig===drawn&&form.pics!==pics){form.pics=pics;putViewer($(".name .pane"),d.pages)}
  if(sig!==drawn){
    drawn=sig;
    const input=el("input",{value:d.name,id:"nm",autocomplete:"off",spellcheck:true,enterKeyHint:"done",placeholder:"Datum Absender Dokumentart"});
    form={id:d.id,input,pics,folder:folderOf(d),picked:d.folder!=null,chips:labelled("Datum"),parts:labelled("Absender und Art"),places:labelled("Andere Ordner"),err:el("div",{class:"err",role:"alert"}),go:el("button",{class:"main grow"}),path:el("span"),head:el("h2"),info:el("div",{class:"info"}),rail:el("nav",{class:"rail","aria-label":"Briefe"})};
    input.oninput=()=>{const at=input.selectionStart,c=input.value.replace(/[\\/:*?"<>|]/g,"-");if(c!==input.value){input.value=c;input.setSelectionRange(at,at)}paintForm();save()};
    const f=el("form",{autocomplete:"off"},form.head,form.info,el("label",{class:"nm"},el("span",{class:"lbl",textContent:"Name"}),el("span",{class:"field"},input,".pdf")),el("div",{class:"sugg"},form.chips,form.parts),el("span",{class:"lab",textContent:"Ordner"}),
      el("button",{type:"button",class:"folder",html:icon("folder"),"aria-label":"Ordner wählen",onclick:()=>pickFolder(form.folder)},form.path),form.places,form.err,
      el("div",{class:"row"},inInbox()?el("button",{type:"button",textContent:"Überspringen",title:"Schliessen, die Datei bleibt im Eingang",onclick:skip}):el("button",{type:"button",textContent:"Zurück",onclick:()=>{save.now();mode="sort";drawn="";draw()}}),form.go));
    // Mit der Bildschirmtastatur schliesst Enter zuerst nur die Tastatur, damit man den Ordner noch sieht.
    f.onsubmit=e=>{e.preventDefault();if(document.body.classList.contains("typing"))input.blur();else submit()};
    input.onfocus=()=>{if(NARROW.matches&&COARSE.matches){kb.on=true;fit();setTimeout(()=>{if(kb.on&&!kb.open)document.body.classList.add("above")},900)}};
    input.onblur=()=>{kb.on=false;document.body.classList.remove("above");fit()};
    kb.on=false;document.body.classList.remove("above");fit();
    $("#view").replaceChildren(el("div",{class:"name"+(S.docs.length>1?" many":"")},form.rail,el("div",{class:"pane"}),f));putViewer($(".name .pane"),d.pages);$("#bar").replaceChildren();$("#bar").className="";
  }
  paintForm();
}
// Tippt man auf die Seite, einen Zoomknopf oder einen Vorschlag, bleibt die Tastatur offen.
$("#view").addEventListener("mousedown",e=>{if(document.body.classList.contains("typing")&&e.target!==form.input)e.preventDefault()});
const esc_=x=>x.replace(/[.*+?^${}()|[\]\\]/g,"\\$&"),find=x=>new RegExp("(^|\\s)"+esc_(x)+"(?=\\s|$)","i");
const has=(v,x)=>find(x).test(v),without=(v,x)=>v.replace(find(x),"").trimStart();
const addSender=(v,x)=>{const m=v.match(/^(\d{4}(-\d{2}){0,2}\s*)?(.*)$/);return((m[1]||"").trimEnd()+" "+x+" "+m[3]).trimStart()};
function paintForm(){
  const d=S.docs.find(x=>x.id===form.id);if(!d)return;
  const n=S.docs.indexOf(d)+1,v=form.input.value;
  form.head.replaceChildren(S.docs.length>1?`Brief ${n} von ${S.docs.length}`:"Brief benennen",el("small",{textContent:plural(d.pages.length,"Seite","Seiten")}));
  const rk=JSON.stringify([S.docs.map(x=>[x.id,x.name,x.filing,x.error,x.pages[0],S.pages[x.pages[0]].v]),current]);
  if(form.rail.dataset.k!==rk){form.rail.dataset.k=rk;$(".name").classList.toggle("many",S.docs.length>1);form.rail.replaceChildren(...S.docs.map((x,i)=>{const im=new Image();im.alt="";im.src=thumb(x.pages[0]).src;const b=el("button",{type:"button",onclick:()=>{save.now();current=x.id;drawn="";draw()}},im,el("span",{},x.name||x.original?.replace(/\.pdf$/i,"")||`Brief ${i+1}`,el("small",{textContent:x.filing?" wird abgelegt …":x.error?" nicht abgelegt":""})));if(x.id===current)b.setAttribute("aria-current","true");return b}))}
  const reading=d.pages.some(p=>["wait","run"].includes(S.pages[p].ocr)),key=JSON.stringify([d.dates,reading,v.slice(0,10)]);
  if(form.chips.dataset.k!==key){form.chips.dataset.k=key;form.chips.replaceChildren(...d.dates.map(x=>el("button",{type:"button",textContent:x,"aria-pressed":String(v.startsWith(x)),onclick:()=>{form.input.value=(x+" "+form.input.value.replace(/^\d{4}-\d{2}(-\d{2})?\s*/,"")).trimEnd()+" ";form.input.focus();paintForm();save()}})),...(reading?[el("span",{class:"busy",textContent:"Text wird erkannt …"})]:d.dates.length?[]:[el("span",{textContent:"Kein Datum im Text gefunden"})]))}
  // Absender und Dokumentart zum Antippen. Nochmals antippen nimmt sie wieder heraus.
  const h=d.hint,parts=h?[h.sender,...h.kinds].filter(Boolean):[],tk=JSON.stringify([parts,v]);
  if(form.parts.dataset.k!==tk){form.parts.dataset.k=tk;form.parts.hidden=!parts.length;form.parts.replaceChildren(...parts.map((x,i)=>{const on=has(v,x);return el("button",{type:"button",class:"hint",textContent:x,"aria-pressed":String(on),onclick:()=>{form.input.value=on?without(form.input.value,x):i===0&&h.sender?addSender(form.input.value,x):(form.input.value.trimEnd()+" "+x).trimStart()+" ";form.input.focus();paintForm();save()}})}))}
  // Solange niemand selbst gewählt hat, folgt der Ordner dem Vorschlag.
  if(!form.picked&&!d.filing)form.folder=folderOf(d);
  form.path.textContent=form.folder==null?"Ordner wählen":esc(form.folder);form.path.className=form.folder==null?"ask":"";
  const ik=JSON.stringify([d.original,d.untouched,v]);
  if(inInbox()&&form.info.dataset.k!==ik){form.info.dataset.k=ik;const old=d.original?.replace(/\.pdf$/i,"");form.info.replaceChildren(
    ...(old&&old!==v.trim()?[el("p",{},"Bisher: ",el("button",{type:"button",class:"link",title:"Diesen Namen übernehmen",textContent:old,onclick:()=>{form.input.value=old;paintForm();save()}}))]:[]),
    el("p",{textContent:d.untouched?"Bleibt unverändert, wird nur umbenannt und verschoben.":d.pages.every(p=>S.pages[p]?.digital)?"Wird neu gespeichert. Das Aussehen bleibt, der Text wird durchsuchbar, falls er es noch nicht war.":"Wird neu gespeichert, mit ausgerichteten Seiten und Text."}),
    ...(!d.untouched&&d.original?[el("button",{type:"button",class:"link",textContent:"Lieber das Original behalten",onclick:()=>openFiles([d.original],true)})]:[]))}
  const good=h?h.folders:[],places=[...new Set([...good,...(inInbox()?[]:[S.default_folder]),...S.recent])].filter(x=>x!=null&&x!==form.folder&&!(inInbox()&&x===S.default_folder)).slice(0,7),pk=JSON.stringify([places,good]);
  if(form.places.dataset.k!==pk){form.places.dataset.k=pk;form.places.hidden=!places.length;form.places.replaceChildren(...places.map(x=>el("button",{type:"button",textContent:x?x.split("/").pop():"OneDrive",title:esc(x),class:good.includes(x)?"hint":"",onclick:()=>{form.folder=x;form.picked=true;paintForm();save.now()}})))}
  const ek=(d.error||"")+(d.suggest||"");
  if(form.err.dataset.k!==ek){form.err.dataset.k=ek;form.err.replaceChildren(...(d.error?[el("span",{textContent:d.error})]:[]),...(d.suggest?[el("button",{type:"button",textContent:`Als «${d.suggest}» ablegen`,onclick:()=>{form.input.value=d.suggest;submit()}})]:[]))}
  form.input.disabled=d.filing;form.go.disabled=d.filing||!v.trim()||form.folder==null;
  form.go.textContent=d.filing?(reading?"Text wird noch erkannt …":"Wird abgelegt …"):"Ablegen";
}
let typing;
function save(){clearTimeout(typing);typing=setTimeout(save.now,600)}
save.now=()=>{clearTimeout(typing);const d=S.docs.find(x=>x.id===form?.id);if(d&&!d.filing&&(d.name!==form.input.value||form.picked&&d.folder!==form.folder||d.error))call("api/op",{op:"edit",doc:form.id,name:form.input.value,...(form.picked?{folder:form.folder}:{})}).then(s=>{S=s;if(mode==="name")paintForm()}).catch(()=>{})};
async function skip(){
  clearTimeout(typing);const at=S.docs.findIndex(d=>d.id===form.id),next=S.docs[at+1]||S.docs[at-1],id=form.id;
  if(next)current=next.id;form=null;await act({op:"close",doc:id});if(onStart())readInbox();
}
async function submit(){
  clearTimeout(typing);if(!form.input.value.trim()||form.folder==null)return;form.input.blur();
  const id=form.id;
  if(await act({doc:id,name:form.input.value,folder:form.folder},"api/file")){const next=S.docs.find(d=>!d.filing);if(next&&S.docs.find(d=>d.id===id)?.filing){current=next.id;drawn="";draw()}clearTimeout(timer);timer=setTimeout(refresh,500)}
}
/* Ein Fehler bei einem früheren Brief soll nicht untergehen */
setInterval(()=>{if(mode!=="name"||!S||$("#note").classList.contains("on"))return;const d=S.docs.find(x=>x.error&&x.id!==current);if(d&&!d.told){told.has(d.id+d.error)||(told.add(d.id+d.error),note(`«${d.name}»: ${d.error}`,{label:"Zeigen",run:()=>{save.now();current=d.id;drawn="";draw()}}))}},1000);
const told=new Set();

/* Ordnerwahl ------------------------------------------------------------- */
let fpath="";
async function openPath(p){
  const dlg=$("#folders"),list=$(".list",dlg);fpath=p;$(".newf",dlg).hidden=true;$("#fNew").disabled=true;$("h2",dlg).textContent=p?p.split("/").pop():"OneDrive";$("#fUp").disabled=!p;$("#fPick").disabled=true;
  list.replaceChildren(el("p",{class:"busy",textContent:"Ordner werden geladen …"}));
  try{const r=await call("api/folders?path="+encodeURIComponent(p));if(fpath!==p)return;$("#fPick").disabled=$("#fNew").disabled=false;
    list.replaceChildren(...(r.folders.length?r.folders.map(n=>el("button",{html:icon("folder"),onclick:()=>openPath(p?p+"/"+n:n)},el("span",{class:"grow",textContent:n}),el("span",{html:icon("right")}))):[el("p",{textContent:"Keine Unterordner."})]))}
  catch(e){if(fpath===p)list.replaceChildren(el("p",{textContent:e.message}),...(p?[el("p",{},el("button",{textContent:"Zur obersten Ebene",onclick:()=>openPath("")}))]:[]))}
}
function pickFolder(p){openPath((p||(inInbox()?(S.recent[0]||"").split("/").slice(0,1).concat("").join("/"):"")).split("/").slice(0,-1).join("/"));$("#folders").showModal()}
$("#fUp").innerHTML=icon("left");$("#fUp").onclick=()=>openPath(fpath.split("/").slice(0,-1).join("/"));
$("#fNew").innerHTML=icon("newfolder");$("#fNew").append("Neuer Ordner");
$("#fNew").onclick=()=>{const f=$(".newf");f.hidden=!f.hidden;$(".err",f).textContent="";$("#fName").value="";if(!f.hidden)$("#fName").focus()};
$(".newf").onsubmit=async e=>{
  e.preventDefault();const b=$("#fMake"),err=$(".newf .err"),name=$("#fName").value.trim();if(!name||b.disabled)return;
  b.disabled=true;err.textContent="";
  try{const r=await call("api/folders",{parent:fpath,name});$("#fName").blur();openPath(r.path)}
  catch(x){err.textContent=x.message}finally{b.disabled=false}
};
$("#fClose").onclick=()=>$("#folders").close();
$("#fPick").onclick=()=>{form.folder=fpath;form.picked=true;$("#folders").close();paintForm();save.now()};

document.addEventListener("visibilitychange",()=>{if(!document.hidden)refresh()});
refresh().then(()=>{pollScanner();readSystem();readInbox()});
