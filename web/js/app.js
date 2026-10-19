// Карта только отображает снимок состояния; движение рассчитывает источник.
(() => {
  'use strict';
  const $=id=>document.getElementById(id);
  const svg=$('network');
  const ns='http://www.w3.org/2000/svg';
  let state=null, selected=null, demo=true;
  function el(tag,attrs={},text='') {
    const node=document.createElementNS(ns,tag);
    Object.entries(attrs).forEach(([key,value])=>node.setAttribute(key,value));
    if(text) node.textContent=text;
    return node;
  }
  function color(road) {
    if(road.status==='closed'||!Number.isFinite(road.queue)||!(road.capacity>0))return '#94a3b8';
    const ratio=road.queue/road.capacity;
    return ratio<.3?'#219477':ratio<=.6?'#e1ad35':'#dc6363';
  }
  function fillList(id,items) {
    $(id).replaceChildren(...items.map(text=>{const li=document.createElement('li');li.textContent=text;return li;}));
  }
  function card() {
    if(!selected)return;
    const node=state.intersections.find(x=>x.id===selected);
    if(!node){selected=null;$('details').textContent='Выберите перекрёсток.';return;}
    const roads=state.roads.filter(r=>r.to===selected);
    const dl=document.createElement('dl');
    const entries=[['Обозначение',node.id],...roads.map(r=>[
      `Подход ${r.from} → ${r.to}`,
      r.status==='closed'?'Закрыт':Number.isFinite(r.queue)?`Очередь: ${r.queue} / ${r.capacity}`:'Нет данных'
    ])];
    for(const [name,value] of entries){const dt=document.createElement('dt');dt.textContent=name;const dd=document.createElement('dd');dd.textContent=value;dl.append(dt,dd);}
    $('details').replaceChildren(dl);
  }
  function render() {
    const points=new Map(state.intersections.map(n=>[n.id,n]));
    const roads=new Map(state.roads.map(r=>[r.id,r]));
    const fragment=document.createDocumentFragment();
    // Декоративные кварталы не участвуют в расчётах дорожной сети.
    for(const x of [152,392])for(const y of [112,332]){
      fragment.append(el('rect',{x,y,width:176,height:156,rx:18,fill:'#e2ece5'}));
      fragment.append(el('rect',{x:x+16,y:y+16,width:66,height:52,rx:7,fill:'#cad8d4',stroke:'#f8fbfa','stroke-width':3}));
      fragment.append(el('rect',{x:x+96,y:y+16,width:63,height:83,rx:7,fill:'#d0dce2',stroke:'#f8fbfa','stroke-width':3}));
      fragment.append(el('rect',{x:x+16,y:y+85,width:66,height:54,rx:7,fill:'#d5dfd9',stroke:'#f8fbfa','stroke-width':3}));
      for(const [tx,ty] of [[114,123],[140,123]]){
        fragment.append(el('circle',{cx:x+tx,cy:y+ty,r:11,fill:'#a8c5b0'}));
        fragment.append(el('circle',{cx:x+tx-2,cy:y+ty-2,r:7,fill:'#b9d3be'}));
      }
    }
    // Координаты источника должны соответствовать пространству SVG 720 × 600.
    for(const road of state.roads){
      const a=points.get(road.from),b=points.get(road.to);
      const dx=b.x-a.x,dy=b.y-a.y,len=Math.hypot(dx,dy);
      const ox=-dy/len*10,oy=dx/len*10;
      fragment.append(el('line',{x1:a.x+ox,y1:a.y+oy,x2:b.x+ox,y2:b.y+oy,stroke:color(road),'stroke-width':21,'stroke-linecap':'round'}));
      fragment.append(el('line',{x1:a.x+ox,y1:a.y+oy,x2:b.x+ox,y2:b.y+oy,stroke:'#465562','stroke-width':16,'stroke-linecap':'round'}));
      fragment.append(el('line',{x1:a.x,y1:a.y,x2:b.x,y2:b.y,stroke:'#d6dee2','stroke-width':1,'stroke-dasharray':'7 9'}));
    }
    if($('show-cars').checked)for(const car of state.vehicles){
      const road=roads.get(car.roadId),a=points.get(road.from),b=points.get(road.to);
      const dx=b.x-a.x,dy=b.y-a.y,len=Math.hypot(dx,dy);
      const x=a.x+dx*car.progress-dy/len*10,y=a.y+dy*car.progress+dx/len*10;
      const palette=['#67d9d0','#ffcf72','#f6f8fc','#8eb6ff','#f19c9c'];
      const hash=String(car.id).split('').reduce((sum,c)=>sum+c.charCodeAt(0),0);
      const auto=el('g',{class:'car',transform:`translate(${x} ${y}) rotate(${Math.atan2(dy,dx)*180/Math.PI})`});
      auto.append(el('rect',{x:-12,y:-5,width:24,height:12,rx:4,fill:'#1d2938',opacity:.25}));
      for(const wx of [-7,6])for(const wy of [-6,4])auto.append(el('rect',{x:wx,y:wy,width:4,height:2,rx:.7,fill:'#182533'}));
      auto.append(el('rect',{x:-12,y:-5,width:24,height:10,rx:3.5,fill:palette[hash%palette.length]}));
      auto.append(el('path',{d:'M 2 -4 L 5 -3 L 5 3 L 2 4 Z',fill:'#274b65'}));
      auto.append(el('path',{d:'M -7 -3 L -4 -4 L -4 4 L -7 3 Z',fill:'#365c72'}));
      auto.append(el('rect',{x:-3,y:-3.5,width:4,height:7,rx:1,fill:palette[hash%palette.length],stroke:'white','stroke-width':.35}));
      for(const ly of [-4,2]){
        auto.append(el('rect',{x:10,y:ly,width:2,height:2,rx:.5,fill:'#fff6cc'}));
        auto.append(el('rect',{x:-12,y:ly,width:1.5,height:2,rx:.4,fill:'#e56161'}));
      }
      fragment.append(auto);
    }
    for(const node of state.intersections.filter(n=>!n.boundary)){
      const group=el('g',{class:'junction',tabindex:0,role:'button','aria-label':`Перекрёсток ${node.id}`});
      const incoming=state.roads.filter(r=>r.to===node.id&&r.status!=='closed');
      const known=incoming.filter(r=>Number.isFinite(r.queue)&&r.capacity>0);
      const aggregate={queue:known.reduce((s,r)=>s+r.queue,0),capacity:known.reduce((s,r)=>s+r.capacity,0)};
      group.append(el('circle',{cx:node.x,cy:node.y,r:22,fill:'#465562',stroke:selected===node.id?'#008d85':'#e4ebee','stroke-width':3}));
      group.append(el('circle',{cx:node.x,cy:node.y,r:8,fill:color(aggregate),stroke:'#ffffff','stroke-width':2}));
      if($('show-labels').checked)group.append(el('text',{x:node.x,y:node.y-28,'text-anchor':'middle',fill:'#18364b','font-size':14,'font-weight':700},node.id));
      function choose(){selected=node.id;render();}
      group.addEventListener('click',choose);
      group.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();choose();}});
      fragment.append(group);
    }
    // Сохраняем клавиатурный фокус при обновлении карты.
    const focused=svg.contains(document.activeElement)?document.activeElement.getAttribute('aria-label'):null;
    svg.replaceChildren(fragment);
    if(focused)Array.from(svg.querySelectorAll('.junction')).find(n=>n.getAttribute('aria-label')===focused)?.focus();
    const visible=state.vehicles.filter(car=>{
      const road=roads.get(car.roadId),a=points.get(road.from),b=points.get(road.to);
      const x=a.x+(b.x-a.x)*car.progress,y=a.y+(b.y-a.y)*car.progress;
      return x>=0&&x<=720&&y>=0&&y<=600;
    }).length;
    $('counter').textContent=`${visible} автомобилей`;
    fillList('notifications',state.notifications||[]);fillList('event-list',state.notifications||[]);card();
  }
  function validate(s){
    if(!s||!['intersections','roads','vehicles'].every(k=>Array.isArray(s[k])))throw Error('Нужны массивы intersections, roads, vehicles');
    const points=new Map(s.intersections.map(n=>[n.id,n]));
    if(points.size!==s.intersections.length||s.intersections.some(n=>typeof n.id!=='string'||!Number.isFinite(n.x)||!Number.isFinite(n.y)))throw Error('Некорректные перекрёстки');
    const roads=new Map(s.roads.map(r=>[r.id,r]));
    if(roads.size!==s.roads.length||s.roads.some(r=>!points.has(r.from)||!points.has(r.to)||Math.hypot(points.get(r.from).x-points.get(r.to).x,points.get(r.from).y-points.get(r.to).y)===0))throw Error('Некорректные дороги');
    if(s.vehicles.some(v=>!roads.has(v.roadId)||!Number.isFinite(v.progress)||v.progress<0||v.progress>1))throw Error('Некорректные автомобили');
    if(s.notifications!==undefined&&(!Array.isArray(s.notifications)||s.notifications.some(x=>typeof x!=='string')))throw Error('Некорректные уведомления');
  }
  // Точка подключения будущего сервера. API endpoint пока не существует.
  window.TrafficMap={setState(snapshot){validate(snapshot);state=JSON.parse(JSON.stringify(snapshot));demo=false;$('source').textContent='Внешний источник данных';render();}};
  document.querySelectorAll('nav button').forEach(button=>button.addEventListener('click',()=>{
    document.querySelectorAll('.page').forEach(page=>page.hidden=page.id!==button.dataset.page);
    document.querySelectorAll('nav button').forEach(b=>b.removeAttribute('aria-current'));
    button.setAttribute('aria-current','page');
  }));
  ['show-cars','show-labels'].forEach(id=>$(id).addEventListener('change',render));
  const start=performance.now();
  function tick(){if(demo){state=window.TrafficDemo.snapshot((performance.now()-start)/1000);render();}}
  tick();setInterval(tick,100);
})();
