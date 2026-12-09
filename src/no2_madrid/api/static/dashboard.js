"use strict";
let currentData = null, simulationReference = null;
const $ = id => document.getElementById(id);
const nf = new Intl.NumberFormat("es-ES", {maximumFractionDigits: 1, minimumFractionDigits: 1});
const date = value => new Intl.DateTimeFormat("es-ES", {timeZone:"Europe/Madrid", day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"}).format(new Date(value));
const scenarioDate = value => new Intl.DateTimeFormat("es-ES", {timeZone:"Europe/Madrid", year:"numeric",day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"}).format(new Date(value));
function node(tag, className, text) { const el=document.createElement(tag); if(className)el.className=className; if(text!==undefined)el.textContent=text; return el; }
function number(value) {return typeof value==="number"&&Number.isFinite(value)?nf.format(value):"—";}
async function request(path, options={}) {
  const headers=options.body?{"Content-Type":"application/json"}:{};
  const response=await fetch(path,{...options,headers});
  const data=await response.json(); if(!response.ok)throw new Error(data.message||"No se pudieron consultar los datos."); return data;
}
function render(data) {
  currentData=data; const f=data.forecast,o=data.observation;
  $('forecast-value').textContent=number(f?.prediction);
  $('forecast-target').textContent=f?`Para ${date(f.target_timestamp)} · Madrid`:"Todavía no hay una predicción emitida";
  $('forecast-status').textContent=f?(f.is_stale?"Dato desactualizado":"Predicción disponible"):"Sin predicción";
  $('observed-value').textContent=number(o?.no2_mean);
  $('observation-time').textContent=o?`${date(o.timestamp)} · Madrid`:"No hay observaciones disponibles";
  $('observation-status').textContent=o?.is_stale?"Observación desactualizada":"NO₂ medio entre estaciones";
  $('coverage-value').textContent=number(Number.isFinite(o?.no2_coverage)?o.no2_coverage*100:null);
  $('coverage-bar').style.width=`${Math.max(0,Math.min(100,(o?.no2_coverage||0)*100))}%`;
  $('station-count').textContent=o?.no2_valid_stations!=null?`${o.no2_valid_stations} estaciones con datos válidos`:"Sin recuento de estaciones";
  $('warning').hidden=!data.warnings.length; $('warning').textContent=data.warnings.join(". ");
  drawChart(data); renderFactors(data.explanation); renderHours(data);
}
function svg(tag, attrs, text) { const el=document.createElementNS("http://www.w3.org/2000/svg",tag); for(const[k,v]of Object.entries(attrs))el.setAttribute(k,String(v)); if(text!==undefined)el.textContent=text; return el; }
function drawChart(data) {
  const container=$('chart');container.replaceChildren(); const rows=data.recent_observations;
  const points=rows.filter(r=>Number.isFinite(r.no2_mean)); const f=data.forecast;
  if(!points.length){container.append(node('p','empty','Todavía no hay observaciones recientes para representar.'));return;}
  const width=700,height=240,left=42,right=30,top=20,bottom=37;
  const times=points.map(r=>Date.parse(r.timestamp));if(f)times.push(Date.parse(f.target_timestamp));
  const min=Math.min(...times),max=Math.max(...times)+3600000,ceiling=Math.ceil(Math.max(10,...points.map(r=>r.no2_mean),f?.prediction||0)*1.25/10)*10;
  const x=t=>left+(t-min)/(max-min||1)*(width-left-right),y=v=>height-bottom-v/ceiling*(height-top-bottom);
  const root=svg('svg',{viewBox:`0 0 ${width} ${height}`,role:'presentation'});root.append(svg('text',{x:0,y:10,fill:'#83969e','font-size':12},'µg/m³'));
  for(let i=0;i<5;i++){const value=ceiling*i/4,yy=y(value);root.append(svg('line',{x1:left,y1:yy,x2:width-right,y2:yy,stroke:'#e9eff1','stroke-dasharray':i?'3 4':'0'}));root.append(svg('text',{x:left-11,y:yy+4,'text-anchor':'end',fill:'#92a1a8','font-size':12},Math.round(value)));}
  let path='',previous=null;for(const row of rows){const time=Date.parse(row.timestamp);if(!Number.isFinite(row.no2_mean)){previous=null;continue;}path+=`${previous!==null&&time-previous<=3600000?'L':'M'}${x(time).toFixed(2)},${y(row.no2_mean).toFixed(2)} `;previous=time;}
  root.append(svg('path',{d:path,fill:'none',stroke:'#138387','stroke-width':2.4,'stroke-linecap':'round','stroke-linejoin':'round'}));
  for(let i=0;i<5;i++){const time=min+(max-min)*i/4;const label=new Intl.DateTimeFormat('es-ES',{timeZone:'Europe/Madrid',day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'}).format(new Date(time));root.append(svg('text',{x:x(time),y:height-10,'text-anchor':i===0?'start':i===4?'end':'middle',fill:'#8a9ca5','font-size':12},label));}
  if(f){const xx=x(Date.parse(f.target_timestamp)),yy=y(f.prediction);root.append(svg('line',{x1:xx,y1:top,x2:xx,y2:height-bottom,stroke:'#edc5a5','stroke-dasharray':'4 5'}));root.append(svg('circle',{cx:xx,cy:yy,r:7,fill:'#f2a66d',stroke:'white','stroke-width':2}));const label=svg('text',{x:xx-11,y:Math.max(18,yy-13),'text-anchor':'end',fill:'#b47c4c','font-size':12,'font-weight':600},`${number(f.prediction)} · predicción`);root.append(label);}
  container.append(root);
}
function renderFactors(explanation){const list=$('factors-list');list.replaceChildren();if(explanation.status!=='available'){list.append(node('p','empty',explanation.reason));return;}
  const factors=explanation.features.slice(0,7),max=Math.max(...factors.map(f=>Math.abs(f.contribution)),.1);
  for(const f of factors){const row=node('div','factor-row'),label=node('span','factor-label',f.label),plot=node('div','factor-plot'),bar=node('span',`factor-bar ${f.contribution>=0?'positive':'negative'}`);bar.style.width=`${Math.abs(f.contribution)/max*48}%`;plot.append(bar);row.append(label,plot,node('span','factor-value',`${f.contribution>=0?'+':''}${number(f.contribution)}`));list.append(row);}
  $('explanation-note').textContent=`Impactos en µg/m³ respecto a un valor base de ${number(explanation.base_value)}. Describen esta predicción, no causas físicas.`;
}
function renderHours(data){const list=$('historical-hours');list.replaceChildren();for(const item of data.historical_hours){const row=node('div','hour-row'),main=node('div','hour-main',`${String(item.hour).padStart(2,'0')}:00 h`);main.append(node('small','',`${item.days} días con datos · mediana`));const measure=node('div','hour-measure',number(item.median_no2));measure.append(node('small','',' µg/m³'));row.append(main,measure);list.append(row);}
  if(!data.historical_hours.length)list.append(node('p','empty','No hay al menos tres días válidos por hora para comparar horarios.'));
  const profile=data.historical_profile;$('history-basis').textContent=`${profile.days_with_data} días con datos dentro de los últimos 28. Comparación de medianas entre las 08:00 y las 22:00, hora de Madrid. No anticipa el aire de mañana.`;
}
async function refresh(){const button=$('refresh-button');button.disabled=true;try{render(await request('/dashboard/data'));}catch(error){$('warning').hidden=false;$('warning').textContent=error.message;}finally{button.disabled=false;}}
function showSimulationReference(reference){
  simulationReference=reference;
  for(const input of $('simulation-fields').querySelectorAll('input')){
    const value=reference.inputs[input.name];input.value=value==null?'':String(Number(value.toFixed(2)));input.dataset.referenceDisplay=input.value;
  }
  $('simulation-reference').textContent=`Valores observados: ${scenarioDate(reference.observation_timestamp)} · Origen: ${scenarioDate(reference.origin_timestamp)} · Objetivo: ${scenarioDate(reference.target_timestamp)} (Madrid).${reference.reference_is_stale?' La referencia está archivada: el resultado no representa una predicción para hoy.':''}`;
  $('simulation-fields').disabled=false;
}
async function loadSimulation(){
  $('simulation-fields').disabled=true;
  try{showSimulationReference(await request('/simulation/context'));}
  catch(error){simulationReference=null;$('simulation-reference').textContent=error.message;}
}
async function simulate(event){
  event.preventDefault();if(!simulationReference)return;
  const button=$('simulate-button'),result=$('simulation-result');button.disabled=true;
  result.replaceChildren(node('p','empty','Calculando el escenario con el historial de referencia…'));
  const values={};for(const input of $('simulation-fields').querySelectorAll('input'))if(input.value!==''&&(input.dataset.referenceDisplay===''||Number(input.value)!==Number(input.dataset.referenceDisplay)))values[input.name]=Number(input.value);
  try{
    const data=await request('/simulation/predict',{method:'POST',body:JSON.stringify({reference_forecast_id:simulationReference.reference_forecast_id,reference_input_sha256:simulationReference.reference_input_sha256,values})});
    const readings=node('div','simulation-readings');
    for(const[label,value]of [['Simulación',data.prediction],['Base recalculada',data.baseline_prediction],['Diferencia',data.difference_from_baseline]]){
      const card=node('div','simulation-reading');card.append(node('span','',label),node('strong','',`${number(value)} µg/m³`));readings.append(card);
    }
    result.replaceChildren(node('p','historical-label','ESCENARIO HIPOTÉTICO · NO ES UN PRONÓSTICO ACTUAL'),readings,node('p','panel-note',`Para ${scenarioDate(data.target_timestamp)} · Madrid. ${data.modified_fields.length?'Se han modificado '+data.modified_fields.length+' valores de la hora de referencia.':'Sin cambios: coincide con la base recalculada.'}`));
    result.append(node('p','panel-note','Se conserva el historial anterior. El resultado no cambia la predicción principal ni se guarda como un pronóstico emitido.'));
  }catch(error){result.replaceChildren(node('p','warning',error.message));}
  finally{button.disabled=false;}
}
// Reconsultar el backend mientras el panel está abierto, sin iniciar llamadas a Gemini.
setInterval(()=>{if(!document.hidden&&currentData&&!$('refresh-button').disabled)refresh();},300000);
async function analyze(question){const button=$('analyze-button'),result=$('assistant-result');button.disabled=true;button.textContent='Gemini está analizando…';result.replaceChildren(node('p','empty','Contrastando la pregunta con los datos del panel…'));
  try{const response=await request('/assistant/analyze',{method:'POST',body:JSON.stringify({question:question||$('question').value.trim()||'Explica la predicción, sus principales factores y la comparación histórica de horarios.'})});const answer=node('div','assistant-answer'),n=response.narrative;
    if(response.forecast_id!==currentData?.forecast?.forecast_id)await refresh();
    for(const[title,text]of [['Tu predicción en contexto',n.summary],['Horarios y planes',n.outdoor_guidance],['Qué aporta cada variable',n.drivers_explanation]]){answer.append(node('h3','',title),node('p','',text));}const limitations=node('ul','');for(const text of n.limitations)limitations.append(node('li','',text));answer.append(limitations);result.replaceChildren(answer);$('assistant-status').textContent=response.provider==='mock'?'Simulación (mock)':(response.cached?'Análisis guardado':'Gemini');
  }catch(error){result.replaceChildren(node('p','empty',error.message));}finally{button.disabled=false;button.replaceChildren(document.createTextNode('Analizar con Gemini '),node('span','','✧'));}}
$('current-date').textContent=new Intl.DateTimeFormat('es-ES',{timeZone:'Europe/Madrid',day:'numeric',month:'long',year:'numeric'}).format(new Date());
$('refresh-button').addEventListener('click',refresh);$('assistant-form').addEventListener('submit',event=>{event.preventDefault();analyze();});
$('simulation-form').addEventListener('submit',simulate);
$('simulation-reset').addEventListener('click',()=>{$('simulation-result').replaceChildren();loadSimulation();});
document.querySelectorAll('[data-question]').forEach(button=>button.addEventListener('click',()=>{$('question').value=button.dataset.question;analyze(button.dataset.question);}));
document.querySelectorAll('nav a').forEach(link=>link.addEventListener('click',()=>{document.querySelectorAll('nav a').forEach(other=>other.classList.remove('active'));link.classList.add('active');}));
refresh();
loadSimulation();
