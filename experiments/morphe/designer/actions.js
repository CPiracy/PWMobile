"use strict";
function resetSearch(){
  $("search").value="";
  $("all").checked=false;
  $("source").value="";
  listPage=0;
  listSprites();
}
$("slot").onchange=resetSearch;
for(const name of ["search","source","all"]) $(name).oninput=()=>{listPage=0;listSprites()};
$("prev").onclick=()=>{listPage--;listSprites()};
$("next").onclick=()=>{listPage++;listSprites()};
document.querySelectorAll("[data-tab]").forEach(el=>el.onclick=()=>selectTab(el.dataset.tab));
document.querySelectorAll("[data-size]").forEach(el=>el.onclick=()=>{
  checkpoint();
  const [width,height]=el.dataset.size.split(",").map(Number);
  Object.assign(model().layout,{width,height});
  update(true);
});
$("guides").onclick=()=>{grid=!grid;pressed($("guides"),grid);render()};
$("bg").onchange=()=>render();
$("less").onclick=()=>{zoom=Math.max(.5,zoom-.1);render()};
$("more").onclick=()=>{zoom=Math.min(2,zoom+.1);render()};
$("zoom").onclick=()=>{zoom=1;render()};
["a","b"].forEach((id,i)=>$(id).onclick=()=>{current=i;update(true)});
$("duplicate").onclick=()=>{
  checkpoint();
  variants[1-current]=structuredClone(model());
  current=1-current;
  update(true);
};
$("reset").onclick=()=>{checkpoint();variants[current]=byDefault();update(true)};
$("undo").onclick=()=>{
  const entry=history.pop();
  if(!entry)return;
  variants=JSON.parse(entry.snapshot);
  current=entry.current;
  update(true);
};
document.addEventListener("keydown",event=>{
  if((event.ctrlKey||event.metaKey)&&event.code==="KeyZ"&&!event.target.matches("input,textarea")&&!$("exports").open){
    event.preventDefault();$("undo").click();
  }
});
$("open").onclick=()=>$("file").click();
$("file").onchange=async()=>{
  const file=$("file").files[0];
  if(!file)return;
  try{
    if(file.size>100000)throw Error("Файл слишком большой");
    const result=validate(JSON.parse(await file.text()));
    checkpoint();variants[current]=result;update(true);
  }catch(e){message("Не удалось открыть JSON. "+e.message)}
  $("file").value="";
};
$("save").onclick=()=>{
  $("letter").textContent=current?"B":"A";
  $("python").value="Layout(\n"+Object.entries(model().layout).map(([k,v])=>
    "    "+k+"="+(typeof v==="boolean"?(v?"True":"False"):v)+",").join("\n")+"\n)";
  $("exports").showModal();
};
$("close").onclick=()=>$("exports").close();
function download(blob,ext){
  const a=document.createElement("a");
  a.href=URL.createObjectURL(blob);
  a.download="pwm-"+(current?"B":"A")+"-"+(page+1)+"."+ext;
  a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),30000);
}
$("json").onclick=()=>download(new Blob([JSON.stringify(model(),null,2)],{type:"application/json"}),"json");
$("png").onclick=async()=>{
  const canvas=document.createElement("canvas"),v=model(),l=v.layout;
  canvas.width=1600;canvas.height=900;
  try{
    await Promise.all([...Object.values(v.ids),8498].map(id=>imageFor(sprite(id).f)));
    drawScene(canvas.getContext("2d"),1600,900,v,await resources,1.2/Math.min(1600/(l.width+74),900/(l.height+98),1.85),grid);
    canvas.toBlob(blob=>download(blob,"png"));
  }catch(e){alert("Экспорт PNG недоступен. Откройте конструктор через start.cmd или uv run designer.py. "+e.message)}
};
controls();
selectTab("layout");
update(true);
new ResizeObserver(()=>render()).observe($("viewport"));
