// Демонстрационные маршруты от границы до границы.
// Это проверка интерфейса, а не модель светофоров и дистанции.
window.TrafficDemo = (() => {
  const intersections = Array.from({length:9}, (_,i) => ({
    id:`I${i+1}`, x:120+(i%3)*240, y:80+Math.floor(i/3)*220
  }));
  const roads=[];
  function connect(a,b){
    for(const [from,to] of [[a,b],[b,a]])roads.push({
      id:`${from}-${to}`,from,to,capacity:20,queue:0,status:'open'
    });
  }
  for(let i=0;i<9;i++)for(const j of [i%3<2?i+1:-1,i<6?i+3:-1]){
    if(j>=0)connect(`I${i+1}`,`I${j+1}`);
  }
  const routes=[];
  for(let i=0;i<3;i++){
    // Концы вынесены за видимую область SVG: машины плавно появляются и исчезают.
    const left={id:`W${i+1}`,x:-35,y:80+i*220,boundary:true};
    const right={id:`E${i+1}`,x:755,y:80+i*220,boundary:true};
    const top={id:`N${i+1}`,x:120+i*240,y:-35,boundary:true};
    const bottom={id:`S${i+1}`,x:120+i*240,y:635,boundary:true};
    intersections.push(left,right,top,bottom);
    connect(left.id,`I${i*3+1}`);connect(`I${i*3+3}`,right.id);
    connect(top.id,`I${i+1}`);connect(`I${i+7}`,bottom.id);
    const horizontal=[left.id,`I${i*3+1}`,`I${i*3+2}`,`I${i*3+3}`,right.id];
    const vertical=[top.id,`I${i+1}`,`I${i+4}`,`I${i+7}`,bottom.id];
    routes.push(horizontal,[...horizontal].reverse(),vertical,[...vertical].reverse());
  }
  const points=new Map(intersections.map(n=>[n.id,n]));
  const paths=routes.map(nodes=>{
    const segments=nodes.slice(1).map((to,i)=>{
      const from=nodes[i],a=points.get(from),b=points.get(to);
      return {roadId:`${from}-${to}`,length:Math.hypot(b.x-a.x,b.y-a.y)};
    });
    return {segments,total:segments.reduce((sum,s)=>sum+s.length,0)};
  });
  // Фазы фиксированного режима из ТЗ (п. 6.1): цикл 90 с = 2 × (41 зелёный + 3 жёлтый + 1 все красные).
  function phaseAt(t){
    const c=t%90;
    return c<41?'NS_GREEN':c<44?'NS_YELLOW':c<45?'ALL_RED':c<86?'EW_GREEN':c<89?'EW_YELLOW':'ALL_RED';
  }
  function snapshot(seconds){
    const vehicles=paths.flatMap((path,i)=>Array.from({length:4},(_,k)=>{
      // Полный путь вместо перезапуска машины на каждом участке.
      let distance=(seconds*(25+i%3*3)+k*path.total/4+i*17)%path.total;
      for(const segment of path.segments){
        if(distance<segment.length)return {id:`car-${i}-${k}`,roadId:segment.roadId,progress:distance/segment.length};
        distance-=segment.length;
      }
      return {id:`car-${i}-${k}`,roadId:path.segments[0].roadId,progress:0};
    }));
    // Очередь плавно меняется со временем, чтобы цвета дорог были видны в динамике.
    // Результат зависит только от времени, поэтому демо повторяемо.
    const demoRoads=roads.map((road,i)=>{
      const wave=.5+.5*Math.sin(seconds/20+i*1.7);
      const ratio=.68*wave*wave*wave;               // чаще свободно, затор — редкий пик
      const unknown=road.id==='I6-E2';              // пример дороги без данных (серый цвет)
      return {...road,queue:unknown?null:Math.round(ratio*road.capacity),speed:unknown?null:Math.round(15+40*(1-ratio))};
    });
    const demoNodes=intersections.map(n=>n.boundary?n:{...n,mode:'fixed',phase:phaseAt(seconds),recommended:{nsGreen:41,ewGreen:41}});
    // Демо-уведомления: затор там, где самый загруженный подход выше 60 %.
    const alerts=demoNodes.filter(n=>!n.boundary).flatMap(n=>{
      const incoming=demoRoads.filter(r=>r.to===n.id&&Number.isFinite(r.queue));
      const worst=Math.max(...incoming.map(r=>r.queue/r.capacity));
      return worst>.6?[{level:'alert',text:`Высокая загруженность: ${n.id} (${Math.round(worst*100)} %)`,intersectionId:n.id}]:[];
    });
    return {intersections:demoNodes,roads:demoRoads,vehicles,notifications:[...alerts,
      {level:'info',text:'Демо: 12 въездов и выездов на границах карты.'},
      {level:'warn',text:'Дорога I6 → E2 без данных о загрузке (серый цвет).'},
      {level:'info',text:'Машины едут по прямым маршрутам; сигналы светофоров и дистанция в демо не соблюдаются.'}]};
  }
  return {snapshot};
})();
