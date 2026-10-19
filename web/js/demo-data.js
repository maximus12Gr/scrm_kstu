// Временный источник для проверки интерфейса. Не является симулятором.
// Реальные положения автомобилей позже передаёт сервер команды.
window.TrafficDemo = (() => {
  const intersections = Array.from({length:9}, (_,i) => ({
    id:`I${i+1}`, x:120+(i%3)*240, y:80+Math.floor(i/3)*220
  }));
  const roads=[];
  for(let i=0;i<9;i++) {
    for(const j of [i%3<2?i+1:-1, i<6?i+3:-1]) {
      if(j<0) continue;
      for(const [a,b] of [[i,j],[j,i]]) roads.push({
        id:`I${a+1}-I${b+1}`,from:`I${a+1}`,to:`I${b+1}`,
        capacity:20,queue:0,status:'open'
      });
    }
  }
  function snapshot(seconds) {
    return {
      intersections,
      roads:roads.map((road,i)=>({...road,queue:(i*7)%19})),
      vehicles:roads.flatMap((road,i)=>[0,1].map(k=>({
        id:`car-${i}-${k}`,roadId:road.id,
        progress:(seconds*.045+i*.11+k*.5)%1
      }))),
      notifications:['Демонстрационный режим: данные не поступают с сервера.',
        'Цвета дорог показывают тестовые значения очередей.']
    };
  }
  return {snapshot};
})();
