"use strict";
let hits=[],drag=null,version=0,unit=1;
function content(v){
  const error=state.error, filled=state.filled;
  const sample=(value,hint)=>filled?value:hint;
  const digest="39 A6 BC 57 21 93 84 10\nFE DC 9B 25 3D 60 8F AC\n13 57 54 31 9B EF C9 A2\n39 2D FB 67 AA 27 E9 10";
  const tip="Сверьте отпечаток с администратором";
  const values=[
    [error?"Сервер не найден":"",sample(v.address,"Адрес сервера"),"Запомнить сервер"],
    [v.address,"Отпечаток: 39A6BC57…AA27E910",tip],
    ["Отпечаток сервера изменился","Старый: 39A6BC57…AA27E910","Новый: 42D1637B…147F08BA",tip],
    [digest],
    [error?"Неверный логин или пароль":v.server,sample(v.user,"Логин"),sample("••••••••","Пароль"),"Запомнить вход"],
    ["Введите код из приложения-аутентификатора",sample(error?"001234":"287082","000000"),error?"Неверный одноразовый код":""],
    [v.server,v.address,v.user],
    [v.user,v.server]
  ][page];
  let template=forms[page][4];
  if(page===0||page===5){
    if(error||v.layout.reserve_error_space)template=page===0?"TFS":"TFT";
    else values.splice(page===0?0:2,1);
  }
  return {values,template};
}
function drawScene(ctx,W,H,v,images,zoomFactor,lines){
  const l=v.layout, ids=v.ids;
  const k=Math.min(W/(l.width+74),H/(l.height+98),1.85)*zoomFactor;
  const bg=$("bg").value;
  if(bg==="game"){
    const side=Math.max(W/2,H);
    images.slice(0,2).forEach((img,i)=>ctx.drawImage(img,W/2+(i-1)*side,(H-side)/2,side+0.5,side));
    ctx.fillStyle="rgba(13,19,32,.42)";ctx.fillRect(0,0,W,H);
  }
  if(bg==="paper"){ctx.fillStyle="#677183";ctx.fillRect(0,0,W,H)}
  ctx.save();ctx.translate(W/2,H/2);ctx.scale(k,k);
  const localHits=[],warnings=[];
  const hit=(name,x,y,w,h,kind="sprite")=>localHits.push({name,x,y,w,h,kind});
  const ink="#564859";
  const text=(s,x,y,px=20,color=ink,limit=l.width-18,face="Global")=>{
    ctx.font=px+"px "+face+', "Arial Narrow", Arial, sans-serif';
    ctx.fillStyle=color;ctx.textAlign="center";ctx.textBaseline="middle";
    const width=ctx.measureText(s).width;
    if(width>limit+1)warnings.push("Текст шире области · "+s.slice(0,22));
    if(limit>0)ctx.fillText(s,x,y,limit);
    return Math.min(width,limit);
  };
  const top=-l.height/2,bottom=l.height/2,right=l.width/2;
  const close=page===6||(state.switch&&page!==7), one=page===7||(page===0&&!state.switch);
  const disabled=[0,4,5].includes(page)&&!state.filled;
  const b=Geometry.buttons(l),space=Geometry.space(l),ty=top+l.header_padding+l.header_height/2;
  const caption=v.titles[page];
  drawSprite(ctx,ids.frame,0,0,l.width,l.height);
  hit("frame",0,0,l.width,l.height);
  if(v.titleStyle==="plate")drawSprite(ctx,8498,0,ty,Math.min(l.width-100,310),32);
  const tw=text(caption,0,ty,l.header_height,ink,l.width-(close?124:52));
  if(v.titleStyle==="lines"){
    ctx.save();
    ctx.filter="brightness(68%)";
    ctx.globalAlpha=.55;
    const length=Math.max(0,Math.min(78,right-tw/2-(close?75:30)));
    for(const dir of [-1,1]) {
      const x=dir*(tw/2+12+length/2);
      drawSprite(ctx,ids.line,x,ty,length,12,dir===-1);
      hit("line",x,ty,length,24);
    }
    ctx.restore();
  }
  hit("header_padding",0,ty,tw+16,l.header_height,"drag");
  if(close){
    drawSprite(ctx,ids.close,right-39.5,ty,52,52);
    hit("close",right-39.5,ty,52,52);
  }
  const {template,values}=content(v);
  const rows=Geometry.rows(l,template);
  function field(y,w,h){
    ctx.save();ctx.filter="brightness(53%) sepia(22%) hue-rotate(215deg)";
    drawSprite(ctx,ids.field,0,y,w,h);
    ctx.restore();
    drawSprite(ctx,ids.field,0,y,w-4,h-4);
    hit("field",0,y,w,h);
  }
  rows.forEach(({kind,y,height},i)=>{
    const value=values[i];
    y=-y;
    if(kind==="F"){
      field(y,l.field_width,height);
      const native=[0,4,5].includes(page);
      text(value,0,y,native?19:20,native&&!state.filled?"#817987":ink,l.field_width-12,native?"Arial":"Global");
    } else if(kind==="H"){
      field(y,l.digest_width,height);
      value.split("\n").forEach((s,j)=>text(s,0,y+(j-1.5)*l.digest_step,20,ink,l.digest_width-14));
    } else if(kind==="S"||kind==="L"){
      const x=kind==="S"?l.server_toggle_x:l.login_toggle_x;
      drawSprite(ctx,ids.box,x,y,height,height);
      if(state.check)drawSprite(ctx,ids.check,x,y,Math.round(height*28/32),Math.round(height*21/32));
      hit("box",x,y,height,height);
      text(value,(height+l.toggle_gap)/2,y,20,ink,l.width-65);
    } else {
      const red=page===2&&i===0||state.error&&((page===0||page===4)&&i===0||page===5&&i===2);
      text(value,0,y,20,red?"#cc2020":ink);
    }
  });
  const button=(x,role,label,main)=>{
    const w=b.width,h=l.button_height,y=-b.y;
    if(w<1)return;
    const muted=main&&disabled;
    ctx.save();
    if(muted)ctx.filter="grayscale(1) brightness(.77)";
    else if(main&&state.pressed)ctx.filter="brightness(.72)";
    drawSprite(ctx,ids[muted?"secondary":role],x,y,w,h);
    ctx.restore();
    text(label,x,y,l.button_font_size*l.button_text_scale,muted?"#68616e":"#4d3e42",w-12);
    hit(role,x,y,w,h,"button");
  };
  if(!one)button(-b.x,"secondary",v.back[page],false);
  button(one?0:b.x,page===6&&v.silver?"secondary":"primary",v.ok[page],true);
  if(lines){
    ctx.lineWidth=1/k;
    const rule=(x,y,x2,y2,c)=>{
      ctx.strokeStyle=c;ctx.beginPath();ctx.moveTo(x,y);ctx.lineTo(x2,y2);ctx.stroke();
    };
    const tag=(x,y,s,color)=>{
      ctx.font="600 "+(12/k)+"px Segoe UI";const w=ctx.measureText(s).width+14/k;
      ctx.fillStyle=color;ctx.fillRect(x-w/2,y-10/k,w,20/k);
      text(s,x,y,12/k,"white",w,"Segoe UI");
    };
    const teal="#087c80",brown="#9d471c",blue="#3e61a2";
    ctx.setLineDash([5/k,4/k]);
    for(const y of [top,bottom])rule(-right-10,y,right+10,y,blue);
    for(const x of [-right,right])rule(x,top-10,x,bottom+10,blue);
    rule(0,top,0,bottom,teal);
    for(const y of [space.top,space.bottom])rule(-right,-y,right,-y,teal);
    for(const row of rows) {
      ctx.strokeStyle=teal;
      ctx.strokeRect(-l.field_width/2,-row.y-row.height/2,l.field_width,row.height);
    }
    ctx.setLineDash([]);
    tag(0,top-16/k,l.width+" × "+l.height,blue);
    rule(-right+22,top,-right+22,top+l.header_padding,brown);
    tag(-right+22,top+l.header_padding/2,l.header_padding,brown);
    tag(right-15,-space.center,"↕ "+l.spacing,teal);
    if(!one){
      for(const sign of [-1,1]) {
        rule(sign*right,-b.y,sign*(right-l.button_side_padding),-b.y,brown);
        tag(sign*(right-l.button_side_padding/2),-b.y,l.button_side_padding,brown);
      }
      tag(0,-b.y,l.button_spacing,brown);
    }
    rule(one?0:b.x,bottom,one?0:b.x,bottom-l.button_padding,brown);
    tag(one?0:b.x,bottom-l.button_padding/2,l.button_padding,brown);
  }
  ctx.restore();
  return {k,localHits,warnings};
}
async function render(){
  const rev=++version, v=model(), l=v.layout, b=Geometry.buttons(l);
  $("metric").textContent=l.width+" × "+l.height+" ед.";
  $("buttonSize").textContent="Кнопка "+b.width+" × "+l.button_height;
  document.querySelectorAll("[data-size]").forEach(el=>pressed(el,el.dataset.size===l.width+","+l.height));
  $("zoom").textContent=Math.round(zoom*100)+"%";
  const canvas=$("canvas"),W=canvas.clientWidth,H=canvas.clientHeight;
  if(!W||!H)return;
  try{
    const images=await resources;
    await Promise.all([...Object.values(v.ids),8498].map(id=>imageFor(sprite(id).f)));
    if(rev!==version)return;
    const ratio=window.devicePixelRatio||1;
    canvas.width=W*ratio;canvas.height=H*ratio;
    const ctx=canvas.getContext("2d");ctx.scale(ratio,ratio);
    const result=drawScene(ctx,W,H,v,images,zoom,grid);
    unit=result.k;hits=result.localHits.reverse();
    $("wait").hidden=true;
    const problems=Geometry.issues(l);
    $("fit").textContent=problems.length?"Проверьте размеры":"✓ Все формы помещаются";
    $("fit").style.color=problems.length?"#ffb587":"";
    $("warnings").textContent=[...problems,...result.warnings].join(" · ");
  }catch(error){$("wait").hidden=false;$("wait").textContent="Не удалось отрисовать форму. "+error.message}
}
function at(e){
  const box=$("canvas").getBoundingClientRect();
  const x=(e.clientX-box.left-box.width/2)/unit,y=(e.clientY-box.top-box.height/2)/unit;
  return hits.find(h=>Math.abs(x-h.x)<=h.w/2&&Math.abs(y-h.y)<=h.h/2);
}
$("canvas").onpointerdown=e=>{
  const h=at(e);if(!h)return;
  const property=h.kind==="drag"?"header_padding":h.kind==="button"?"button_padding":null;
  drag={h,property,y:e.clientY,start:model().layout[property]};
  $("canvas").setPointerCapture(e.pointerId);
};
$("canvas").onpointermove=e=>{
  const h=at(e);
  $("canvas").style.cursor=h?.kind==="drag"||h?.kind==="button"?"ns-resize":h?"pointer":"default";
  if(!drag?.property)return;
  const dy=Math.round((e.clientY-drag.y)/unit);
  if(!drag.moved&&Math.abs(dy)<2)return;
  if(!drag.moved)checkpoint();
  drag.moved=true;
  change(drag.property,drag.start+(drag.h.kind==="button"?-dy:dy));
};
$("canvas").onpointercancel=()=>drag=null;
$("canvas").onpointerup=()=>{
  if(drag&&!drag.moved){
    if(drag.h.kind==="drag")selectTab("copy");
    else if(drag.h.name==="box"){state.check=!state.check;sync();render()}
    else{$("slot").value=drag.h.name;resetSearch();selectTab("sprites")}
  }
  drag=null;
};
