/* Учебная микросимуляция: фиксированный шаг, полосы, очереди и безопасные фазы.
 * Нет камер, распознавания, реальных контроллеров и поворотов автомобилей.
 * Координаты карты одновременно служат метрами условной модели. */
(function(root){
'use strict';
const DT=.1, GAP=19, SPEED=14, STOP=39, CLEAR=39;
const other=a=>a==='EW'?'NS':'EW';
class Simulation {
 constructor({seed=42,mode='fixed',scenario='normal',pedestrians=true,record=true}={}){
  this.seed=seed>>>0;this.mode=mode;this.scenario=scenario;this.pedEnabled=pedestrians;this.record=record;
  this.time=0;this.serial=0;this.arrivals=0;this.completed=0;this.totalWait=0;this.completedWait=0;this.travel=0;
  this.pedCompleted=0;this.events=[];this.history=[];this.ambulance=null;this.emergencyEnabled=true;
  this.nodes=Array.from({length:9},(_,i)=>({id:`I${i+1}`,x:180+i%3*270,y:120+Math.floor(i/3)*240,
   axis:'NS',stage:'green',elapsed:0,target:41,next:'EW',reason:'Фиксированный план',
   passed:{EW:0,NS:0},recent:[],pedWait:0,pedSince:0,pedBatch:0,pedPhaseAt:0,
   manual:null,priorityUntil:0,priorityId:null,cooldownUntil:0,lastServed:{EW:0,NS:0}}));
  this.lanes=[];
  for(const axis of ['EW','NS'])for(let row=0;row<3;row++)for(const sign of [1,-1]){
   const length=axis==='EW'?960:780;
   const ordered=this.nodes.filter(n=>axis==='EW'?Math.floor((Number(n.id.slice(1))-1)/3)===row:(Number(n.id.slice(1))-1)%3===row).sort((a,b)=>(axis==='EW'?a.x-b.x:a.y-b.y)*sign);
   this.lanes.push({id:`${axis}-${row}-${sign}`,axis,row,sign,length,cars:[],pending:[],nextArrival:1+this.lanes.length*.45,
    marks:ordered.map(n=>({node:n,d:(sign===1?(axis==='EW'?n.x:n.y):(axis==='EW'?900-n.x:720-n.y))+30}))});
  }
  this.nextPed=25;this.log('Система готова. Все изменения фаз проходят защитные интервалы.');
 }
 random(){this.seed=(1664525*this.seed+1013904223)>>>0;return this.seed/4294967296;}
 log(text){if(this.record){this.events.unshift({time:this.time,text});this.events.length=Math.min(100,this.events.length);}}
 setMode(mode){if(!['fixed','adaptive'].includes(mode))return;this.mode=mode;for(const n of this.nodes){n.manual=null;if(n.stage==='green')n.target=mode==='fixed'?41:this.greenDuration(n,n.axis);}this.log(mode==='adaptive'?'Включено адаптивное управление: фазы зависят от очередей.':'Включён фиксированный план: 41 с на каждую ось.');}
 setScenario(s){if(!['normal','rush','drain'].includes(s))return;this.scenario=s;this.log({normal:'Умеренный поток.',rush:'Час пик: усилен поток Восток–Запад.',drain:'Входящий поток снижен. Оставшиеся автомобили продолжают движение.'}[s]);}
 requestPed(id,count=3){const n=this.nodes.find(n=>n.id===id);if(!n)return;if(!n.pedWait)n.pedSince=this.time;n.pedWait+=count;this.log(`${id}: пешеходы запросили переход.`);}
 requestManual(id,axis){const n=this.nodes.find(n=>n.id===id);if(!n||!['EW','NS'].includes(axis))return;n.manual={axis,until:this.time+60};this.log(`${id}: запрос ручного зелёного ${axis}, до 25 с. Ожидание безопасного переключения.`);}
 demand(n,axis){let queue=0,approach=0,wait=0,blocked=0;
  for(const l of this.lanes.filter(l=>l.axis===axis)){
   const mark=l.marks.find(m=>m.node===n);if(!mark)continue;
   for(const c of l.cars)if(c.pos<=mark.d-STOP+.1&&c.pos>mark.d-230){approach++;if(c.speed<.5){queue++;wait=Math.max(wait,c.stopped);}}
   if(l.cars.filter(c=>c.pos>mark.d+CLEAR&&c.pos<mark.d+210).length>=8)blocked++;
  }return {queue,approach,wait,blocked};
 }
 greenDuration(n,axis){const a=this.demand(n,axis),b=this.demand(n,other(axis));
  const wa=1+a.queue*2+a.approach*.5+a.wait*.04,wb=1+b.queue*2+b.approach*.5+b.wait*.04;
  let value=82*wa/(wa+wb);if(a.blocked)value*=.7;
  return Math.max(15,Math.min(60,Math.round(value)));
 }
 occupied(n){return this.lanes.some(l=>{const m=l.marks.find(m=>m.node===n);return m&&l.cars.some(c=>Math.abs(c.pos-m.d)<CLEAR);});}
 priority(n){if(!this.emergencyEnabled||this.time<n.cooldownUntil)return null;
  for(const l of this.lanes){const m=l.marks.find(m=>m.node===n);if(!m)continue;
   const car=l.cars.find(c=>c.emergency&&c.pos<m.d+CLEAR&&c.pos>m.d-240);
   if(car)return {axis:l.axis,id:car.id};
  }return null;
 }
 yellow(n,target,reason){n.stage='yellow';n.elapsed=0;n.next=target;n.reason=reason;}
 signals(){for(const n of this.nodes){
  n.elapsed+=DT;const p=this.priority(n);
  if(n.manual&&this.time>n.manual.until)n.manual=null;
  if(n.stage==='green'){
   const opposite=this.demand(n,other(n.axis));
   // Пешеходы получают фазу после завершения текущего проезда скорой,
   // но ожидание не может бесконечно продлеваться запросами приоритета.
   if(n.pedWait&&this.time-n.pedSince>=18&&n.elapsed>=15&&(!p||this.time-n.pedSince>55)){
    n.priorityId=null;this.yellow(n,'PED','Запрошен пешеходный переход');continue;
   }
   if(p){
    if(p.axis!==n.axis&&n.elapsed>=3){this.yellow(n,p.axis,'Приоритет скорой');continue;}
    if(p.axis===n.axis){
     if(n.priorityId!==p.id){n.priorityId=p.id;n.priorityUntil=this.time+(opposite.queue>10?12:25);this.log(`${n.id}: предоставлен приоритет скорой, максимум ${opposite.queue>10?12:25} с.`);}
     if(this.time<n.priorityUntil){n.reason='Приоритет скорой';continue;}
     n.cooldownUntil=this.time+30;n.priorityId=null;this.yellow(n,other(n.axis),'Ограничение длительности приоритета');continue;
    }
   }else if(n.priorityId){n.priorityId=null;n.cooldownUntil=this.time+20;this.log(`${n.id}: скорая прошла, возврат к обычному управлению.`);this.yellow(n,other(n.axis),'Восстановление после скорой');continue;}
   if(n.manual){
    if(n.manual.axis!==n.axis&&n.elapsed>=3){this.yellow(n,n.manual.axis,'Ручной запрос');continue;}
    if(n.manual.axis===n.axis){if(n.reason!=='Ручное управление'){n.elapsed=0;n.reason='Ручное управление';}if(n.elapsed<25)continue;n.manual=null;}
   }
   if(this.mode==='adaptive'){
    n.target=this.greenDuration(n,n.axis);n.reason='Очередь и ожидание → время зелёного';
    const current=this.demand(n,n.axis);
    if(n.elapsed>=15&&((current.approach===0&&opposite.approach>0)||opposite.wait>80||n.elapsed>=n.target))this.yellow(n,other(n.axis),'Адаптивная смена фазы');
   }else if(n.elapsed>=41)this.yellow(n,other(n.axis),'Фиксированная смена фазы');
  }else if(n.stage==='yellow'&&n.elapsed>=3){n.stage='red';n.elapsed=0;}
  else if(n.stage==='red'&&n.elapsed>=1&&!this.occupied(n)){
   // Дополнительное ожидание освобождения перекрёстка предотвращает конфликт потоков.
   if(n.next==='PED'){
    n.stage='walk';n.elapsed=0;n.pedBatch=n.pedWait;n.pedWait=0;n.pedPhaseAt=this.time;n.reason='Пешеходная фаза: все автомобили стоят';
   }else{n.axis=n.next;n.stage='green';n.elapsed=0;n.target=this.mode==='fixed'?41:this.greenDuration(n,n.axis);n.lastServed[n.axis]=this.time;}
  }else if(n.stage==='walk'&&n.elapsed>=10){this.pedCompleted+=n.pedBatch;n.pedBatch=0;n.stage='ped-clear';n.elapsed=0;}
  else if(n.stage==='ped-clear'&&n.elapsed>=1){n.stage='red';n.elapsed=0;n.next=other(n.axis);}
 }}
 spawn(){
  // Входной RNG не зависит от движения и режима: парные эксперименты имеют одинаковый спрос.
  for(const l of this.lanes){
   while(this.time>=l.nextArrival){l.pending.push({born:l.nextArrival,id:++this.serial});this.arrivals++;
    const base=this.scenario==='drain'?15:this.scenario==='rush'?(l.axis==='EW'?4.2:12):7;
    l.nextArrival+=base*(.8+this.random()*.4);
   }
   const tail=l.cars[l.cars.length-1];
   if(l.pending.length&&(!tail||tail.pos>=GAP)){
    const q=l.pending.shift();l.cars.push({...q,pos:0,speed:0,wait:this.time-q.born,stopped:0,emergency:!!q.emergency,crossed:0});
   }
  }
  if(this.time>=this.nextPed){const id=`I${1+Math.floor(this.random()*9)}`;if(this.pedEnabled)this.requestPed(id,2);this.nextPed+=26+this.random()*14;}
 }
 sendAmbulance(){if(this.ambulance&&this.ambulance.status!=='arrived')return false;
  const l=this.lanes.find(l=>l.axis==='EW'&&l.row===1&&l.sign===1);const id=++this.serial;
  // Добавляется в очередь въезда, не телепортируется через стоящие машины.
  l.pending.unshift({born:this.time,id,emergency:true});this.arrivals++;
  this.ambulance={id,start:this.time,status:'waiting',elapsed:0};this.log('Скорая направлена с запада на восток через I4 → I5 → I6.');return true;
 }
 move(){for(const l of this.lanes){
  l.cars.sort((a,b)=>b.pos-a.pos);
  for(let i=0;i<l.cars.length;i++){
   const c=l.cars[i],old=c.pos;let limit=Infinity;
   if(i>0)limit=l.cars[i-1].pos-GAP;
   for(const m of l.marks){const stop=m.d-STOP;
    if(c.pos<=stop+.001){
     const n=m.node,green=n.stage==='green'&&n.axis===l.axis;
     // Резервируем место за перекрёстком, чтобы не блокировать поперечный поток.
     const nextMark=l.marks.find(mark=>mark.d>m.d);
     const nextStop=nextMark?nextMark.d-STOP:l.length+GAP*5;
     const reserved=l.cars.filter(v=>v.pos>stop&&v.pos<=nextStop).length;
     const room=nextStop-GAP*(reserved+1)>=m.d+CLEAR;
     if(!green||!room)limit=Math.min(limit,stop);
     break;
    }
   }
   const wanted=Math.min(SPEED*(c.emergency?1.18:1),c.speed+3*DT);
   // Упрощённое следование с безопасной остановкой перед жёсткой границей.
   const distance=Math.max(0,limit-c.pos);
   const braking=Number.isFinite(distance)?Math.sqrt(2*4*distance):wanted;
   const next=c.pos+Math.min(wanted,braking)*DT;
   c.pos=Math.max(old,Math.min(next,limit));c.speed=(c.pos-old)/DT;
   if(c.speed<.5){c.wait+=DT;c.stopped+=DT;this.totalWait+=DT;}else c.stopped=0;
   for(const m of l.marks)if(old<m.d&&c.pos>=m.d){m.node.passed[l.axis]++;m.node.recent.push({t:this.time,axis:l.axis});}
   if(c.emergency&&this.ambulance){this.ambulance.status='moving';this.ambulance.elapsed=this.time-this.ambulance.start;}
  }
  const exited=l.cars.filter(c=>c.pos>l.length);
  for(const c of exited){this.completed++;this.completedWait+=c.wait;this.travel+=this.time-c.born;
   if(c.emergency&&this.ambulance){this.ambulance.status='arrived';this.ambulance.elapsed=this.time-this.ambulance.start;this.log(`Скорая завершила маршрут за ${this.ambulance.elapsed.toFixed(1)} с.`);}}
  l.cars=l.cars.filter(c=>c.pos<=l.length);
  this.totalWait+=l.pending.length*DT;
 }}
 step(){this.time=+(this.time+DT).toFixed(6);this.spawn();this.signals();this.move();
  for(const n of this.nodes)n.recent=n.recent.filter(v=>v.t>this.time-60);
  if(this.record&&Math.round(this.time*10)%10===0){this.history.push({...this.metrics(),time:this.time});if(this.history.length>600)this.history.shift();}
 }
 run(seconds){for(let i=0;i<Math.round(seconds/DT);i++)this.step();return this.metrics();}
 metrics(){const cars=this.lanes.flatMap(l=>l.cars),backlog=this.lanes.reduce((s,l)=>s+l.pending.length,0);
  return {cars:cars.length,queue:cars.filter(c=>c.speed<.5).length,backlog,completed:this.completed,arrivals:this.arrivals,
   waitPerDemand:this.arrivals?this.totalWait/this.arrivals:0,totalWait:this.totalWait,
   meanTrip:this.completed?this.travel/this.completed:0,pedCompleted:this.pedCompleted,
   meanSpeed:cars.length?cars.reduce((s,c)=>s+c.speed,0)/cars.length*3.6:0};
 }
 position(l,c){const along=l.sign===1?c.pos-30:(l.axis==='EW'?930:750)-c.pos;
  return l.axis==='EW'?{x:along,y:120+l.row*240+l.sign*10,angle:l.sign===1?0:180}:{x:180+l.row*270-l.sign*10,y:along,angle:l.sign===1?90:-90};
 }
}
root.TrafficSimulation={Simulation,DT,GAP,STOP,CLEAR};
if(typeof module!=='undefined')module.exports=root.TrafficSimulation;
})(typeof window==='undefined'?globalThis:window);
