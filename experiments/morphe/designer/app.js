"use strict";
const $ = id => document.getElementById(id);
if (!window.art) {
  $("wait").textContent = "Нет каталога спрайтов. Проверьте папку assets и запустите start.cmd.";
  throw Error("Missing assets/catalog.js");
}
const forms = [
  ["Сервер","Выбор сервера","Подключиться","Назад","FS","M3 4H21V10H3Z M3 14H21V20H3Z M6 7H8 M6 17H8"],
  ["Доверие","Доверять этому серверу?","Доверять","Не доверять","TFT","M12 2L21 6V12Q20 19 12 22Q4 19 3 12V6Z M8 12L11 15L16 9"],
  ["Смена доверия","Снова доверять серверу?","Доверять снова","Не доверять","TFFT","M12 2L21 6V12Q20 19 12 22Q4 19 3 12V6Z M12 8V13 M12 16V16.3"],
  ["Отпечаток","SHA-256","Копировать","Назад","H","M4 13Q3 3 12 3T20 14 M7 18Q6 16 7 11T13 7T17 12T18 19 M10 21L11 11Q12 9 13 12L14 21"],
  ["Вход","Вход","Войти","Назад","TFFL","M14 3H21V21H14 M2 12H16 M10 6L16 12L10 18"],
  ["Одноразовый код","Одноразовый код","Подтвердить","Назад","TF","M7 2H17Q19 2 19 4V20Q19 22 17 22H7Q5 22 5 20V4Q5 2 7 2 M11 18H13 M9 10H9.2 M12 10H12.2 M15 10H15.2"],
  ["Аккаунт","Аккаунт","Сменить аккаунт","Сменить сервер","TTT","M16 7A4 4 0 1 1 8 7A4 4 0 1 1 16 7 M4 21Q4 14 12 14T20 21"],
  ["Меню","Учебный стенд","Аккаунт","","TT","M3 3H10V10H3Z M14 3H21V10H14Z M3 14H10V21H3Z M14 14H21V21H14Z"]
];
const roles = {
  frame:["Рамка окна",20056,"w"], line:["Линии заголовка",13008,"h"],
  primary:["Подтверждение",7117,"b"], secondary:["Вторичная кнопка",7116,"b"],
  field:["Поле ввода",4617,"i"], box:["Флажок",6987,"t"],
  check:["Отметка",6986,"t"], close:["Крестик",6926,"b"]
};
const groups = {
  "Окно":[["width","Ширина",320,960],["height","Высота",200,620],["header_padding","Отступ сверху",0,65],["header_height","Заголовок",18,46]],
  "Содержимое":[["spacing","Интервал",0,40],["padding_top","Сверху",0,60],["padding_bottom","Снизу",0,60],["text_height","Строка",14,44],["reserve_error_space","Место для ошибки"]],
  "Кнопки":[["button_side_padding","По бокам",0,170],["button_padding","Снизу",0,80],["button_spacing","Между ними",0,150],["button_height","Высота",26,80],["button_font_size","Кегль",12,40],["button_text_scale","Масштаб",0.5,1,0.01]],
  "Поля и флажки":[["field_width","Ширина поля",160,800],["field_height","Высота поля",20,64],["toggle_size","Флажок",16,58],["toggle_gap","Зазор",0,36],["server_toggle_x","X · сервер",-360,0],["login_toggle_x","X · вход",-360,0]],
  "Отпечаток":[["digest_width","Ширина",200,760],["digest_height","Высота",80,340],["digest_step","Шаг строк",14,52]]
};
const specs = Object.values(groups).flat();
const sprite = id => art.sprites[id - 1];
const byDefault = () => ({
  layout:{...art.layout}, ids:Object.fromEntries(Object.entries(roles).map(([k,v])=>[k,v[1]])),
  titles:forms.map(f=>f[1]), ok:forms.map(f=>f[2]), back:forms.map(f=>f[3]), server:"Offline Lab",
  address:"127.0.0.1:19545", user:"Лира", silver:true, titleStyle:"lines"
});
let variants=[byDefault(),byDefault()], current=0, page=4, grid=false, zoom=1, tab="layout";
const state={error:false, filled:true, check:true, switch:false, pressed:false};
const history=[], key="pw.forms.252.v1";
const model = () => variants[current];
const pressed=(el,on)=>el.setAttribute("aria-pressed",String(on));
function validate(v) {
  if (!v || typeof v !== "object") throw Error("Нет настроек");
  const clean=byDefault();
  for(const [name,,min,max] of specs) {
    const value=v.layout?.[name];
    if(min===undefined ? typeof value!=="boolean" :
        !Number.isFinite(value)||value<min||value>max||(name!=="button_text_scale"&&!Number.isInteger(value))) throw Error("Проверьте "+name);
    clean.layout[name]=value;
  }
  for(const name in roles) {
    if(!Number.isInteger(v.ids?.[name]) || !sprite(v.ids[name])) throw Error("Неизвестный спрайт");
    clean.ids[name]=v.ids[name];
  }
  for(const name of ["titles","ok","back"]) {
    if(!Array.isArray(v[name]) || v[name].length!==forms.length ||
       !v[name].every(t=>typeof t==="string"&&t.length<=100)) throw Error("Проверьте подписи");
    clean[name]=v[name];
  }
  for(const name of ["address","user","server"]) {
    if(typeof v[name]!=="string"||v[name].length>100) throw Error("Проверьте текст");
    clean[name]=v[name];
  }
  clean.silver=!!v.silver;
  clean.titleStyle=v.titleStyle==="plate"?"plate":"lines";
  return clean;
}
try {
  const saved=JSON.parse(localStorage.getItem(key));
  if(saved?.length===2) variants=saved.map(validate);
} catch {}
let timer;
function message(t) {
  clearTimeout(timer);
  $("toast").textContent=t;
  $("toast").hidden=false;
  timer=setTimeout(()=>$("toast").hidden=true,3600);
}
function checkpoint() {
  const snapshot=JSON.stringify(variants);
  if(history.at(-1)?.snapshot!==snapshot) history.push({snapshot,current});
  if(history.length>60) history.shift();
}
function update(full=false) {
  try {localStorage.setItem(key,JSON.stringify(variants))} catch {}
  $("undo").disabled=!history.length;
  if(full) sync();
  render();
}
function change(name,value) {
  const spec=specs.find(s=>s[0]===name);
  if(spec[2]!==undefined) value=Math.max(spec[2],Math.min(spec[3],Number(value)));
  model().layout[name]=value;
  const inputs=document.querySelectorAll('[data-field="'+name+'"]');
  for(const el of inputs) {
    if(el.type==="checkbox") el.checked=value;
    else if(el!==document.activeElement || el.type==="range") el.value=value;
  }
  update();
}
function controls(){
  for(const [group,fields] of Object.entries(groups)) {
    const panel=document.createElement("details");
    panel.open=["Окно","Содержимое","Кнопки"].includes(group);
    panel.innerHTML="<summary>"+group+"</summary>";
    for(const [name,title,min,max,step=1] of fields) {
      const row=document.createElement("div");
      row.className="control";
      row.title=name;
      row.innerHTML='<span>'+title+'</span>';
      for(const type of min===undefined?["checkbox"]:["range","number"]){
        const el=document.createElement("input");
        Object.assign(el,{type,min,max,step});
        el.dataset.field=name;
        el.setAttribute("aria-label",group+" · "+title);
        el.onfocus=()=>{if(type==="number")checkpoint()};
        el.onpointerdown=()=>checkpoint();
        el.oninput=()=>{
          if(type==="number"&&(!el.value||!el.validity.valid)) return;
          change(name,type==="checkbox"?el.checked:Number(el.value));
        };
        el.onchange=()=>{if(type==="number") el.value=model().layout[name]};
        row.append(el);
      }
      panel.append(row);
    }
    $("layout").append(panel);
  }
  forms.forEach(([name,,,,,icon],i)=>{
    const el=document.createElement("button");
    el.innerHTML='<svg viewBox="0 0 24 24"><path d="'+icon+'"/></svg>'+name;
    el.onclick=()=>{page=i;state.error=false;sync();render()};
    $("forms").append(el);
  });
  for(const [name,[label]] of Object.entries(roles)) $("slot").add(new Option(label,name));
}
function sync() {
  const v=model();
  [...$("forms").children].forEach((el,i)=>pressed(el,page===i));
  pressed($("a"),current===0);pressed($("b"),current===1);
  $("duplicate").textContent=current===0?"Скопировать A в B →":"← Скопировать B в A";
  document.querySelectorAll("[data-field]").forEach(el=>{
    if(el.type==="checkbox") el.checked=v.layout[el.dataset.field];
    else el.value=v.layout[el.dataset.field];
  });
  $("states").replaceChildren();
  function flag(name,caption,which,local=false) {
    if(!which.includes(page))return;
    const label=document.createElement("label"),box=document.createElement("input");
    box.type="checkbox";
    box.checked=local?v[name]:state[name];
    box.onchange=()=>{
      if(local){checkpoint();v[name]=box.checked}else state[name]=box.checked;
      update();
    };
    label.append(box,caption);$("states").append(label);
  }
  flag("filled","Поля заполнены",[0,4,5]);
  flag("error","Показать ошибку",[0,4,5]);
  flag("check","Галочка",[0,4]);
  flag("switch","Смена аккаунта",[0,1,2,3,4,5]);
  flag("silver","Обе серебристые",[6],true);
  flag("pressed","Кнопка нажата",forms.map((_,i)=>i));
  $("copy").replaceChildren();
  const style=document.createElement("select"), caption=document.createElement("label");
  style.add(new Option("Линии окна загрузки","lines"));
  style.add(new Option("Плашка окна языка","plate"));
  style.value=v.titleStyle;
  style.onchange=()=>{checkpoint();v.titleStyle=style.value;update()};
  caption.append("Оформление заголовка",style);$("copy").append(caption);
  for(const [name,label] of [["titles","Заголовок"],["ok","Основное действие"],["back","Второе действие"],["server","Сервер"],["address","Адрес"],["user","Персонаж"]]){
    if(name==="back"&&page===7)continue;
    const row=document.createElement("label"), input=document.createElement("input");
    input.maxLength=100;
    input.value=Array.isArray(v[name])?v[name][page]:v[name];
    input.onfocus=checkpoint;
    input.oninput=()=>{if(Array.isArray(v[name]))v[name][page]=input.value;else v[name]=input.value;update()};
    row.append(label,input);$("copy").append(row);
  }
  if(tab==="sprites") listSprites();
}
const cache=new Map();
function imageFor(name) {
  if(cache.has(name))return cache.get(name).ready;
  const image=new Image();
  const ready=new Promise((resolve,reject)=>{
    image.onload=()=>resolve(image);
    image.onerror=()=>reject(Error("Нет файла "+name));
  });
  cache.set(name,{image,ready});
  image.src="assets/"+name;
  return ready;
}
function drawSprite(ctx,id,x,y,w,h,mirror=false){
  if(w<=0||h<=0)return;
  const e=sprite(id),image=cache.get(e.f).image;
  let [sx,sy,sw,sh,l,r,t,b]=e.r;
  if(id===20056)[l,r,t,b]=[122,122,60,60];
  const k=Math.min(1,w/Math.max(1,l+r),h/Math.max(1,t+b));
  const ax=[0,l,sw-r,sw],ay=[0,t,sh-b,sh],dx=[0,l*k,w-r*k,w],dy=[0,t*k,h-b*k,h];
  ctx.save();
  ctx.translate(x,y);
  if(mirror)ctx.scale(-1,1);
  for(let i=0;i<3;i++)for(let j=0;j<3;j++){
    const dw=dx[i+1]-dx[i],dh=dy[j+1]-dy[j];
    if(dw>0&&dh>0&&ax[i+1]>ax[i]&&ay[j+1]>ay[j])
      ctx.drawImage(image,sx+ax[i],sy+ay[j],ax[i+1]-ax[i],ay[j+1]-ay[j],dx[i]-w/2,dy[j]-h/2,dw,dh);
  }
  ctx.restore();
}
let listPage=0,listVersion=0;
function listSprites() {
  const active=new Set([...Object.values(model().ids),8498].map(id=>sprite(id).f));
  for(const [name,item] of cache){
    if(item.image.naturalWidth&&!active.has(name))cache.delete(name);
  }
  const version=++listVersion,slot=$("slot").value, selected=sprite(model().ids[slot]);
  const term=$("search").value.trim().toLowerCase().replace(/^#/,"");
  const group=roles[slot][2];
  const matches=art.sprites.filter(e=>
    (!$("source").value||e.s===$("source").value)&&
    (term?(/^\d+$/.test(term)?String(e.id)===term:e.n.toLowerCase().includes(term)||e.a.toLowerCase().includes(term)):
    ($("all").checked||e.tags.includes(group)||e.id===roles[slot][1])));
  const size=10;
  listPage=Math.min(listPage,Math.max(0,Math.ceil(matches.length/size)-1));
  $("count").textContent=matches.length?(listPage*size+1)+"–"+Math.min(matches.length,(listPage+1)*size)+" из "+matches.length:"Нет совпадений";
  $("prev").disabled=!listPage;
  $("next").disabled=(listPage+1)*size>=matches.length;
  $("current").textContent="#"+selected.id+" · "+selected.n+" · "+selected.s;
  $("options").replaceChildren();
  for(const e of matches.slice(listPage*size,(listPage+1)*size)) {
    const btn=document.createElement("button"), tile=document.createElement("canvas"), sub=document.createElement("small");
    tile.width=236;tile.height=100;
    btn.title=e.n+" · "+e.a+" · "+e.r[2]+" × "+e.r[3];
    sub.textContent=e.n;
    btn.append(tile,"#"+e.id+" · "+e.s,sub);
    pressed(btn,e.id===selected.id);
    btn.onclick=()=>{checkpoint();model().ids[slot]=e.id;update(true)};
    $("options").append(btn);
    imageFor(e.f).then(()=>{
      if(version!==listVersion)return;
      const scale=Math.min(222/e.r[2],90/e.r[3]);
      drawSprite(tile.getContext("2d"),e.id,118,50,e.r[2]*scale,e.r[3]*scale);
    }).catch(()=>{sub.textContent="Файл недоступен";btn.disabled=true});
  }
}
function selectTab(name) {
  tab=name;
  document.querySelectorAll("[data-tab]").forEach(el=>{
    $(el.dataset.tab).hidden=el.dataset.tab!==name;
    pressed(el,el.dataset.tab===name);
  });
  if(name==="sprites")listSprites();
}
function decoded(src){
  const image=new Image();image.src=src;return image.decode().then(()=>image);
}
const font=new FontFace("Global","url(assets/font.ttf)");
const resources=Promise.all([decoded("assets/left.png"),decoded("assets/right.png"),font.load().then(f=>document.fonts.add(f)).catch(()=>null)]);
