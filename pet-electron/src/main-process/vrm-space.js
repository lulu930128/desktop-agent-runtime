const {execFile}=require("node:child_process");
const path=require("node:path");
const valid = r => r && [r.x,r.y,r.width,r.height].every(Number.isFinite) && r.width>0 && r.height>0;

// Query on demand. No titles, thumbnails, handles or process list cross the boundary.
function windowEdges(screen, repoRoot) {
  if(process.platform!=="win32") return Promise.resolve([]);
  const python=path.join(repoRoot,"envs/kuro-llm310/python.exe");
  return new Promise(resolve=>execFile(python,["-I","-S","-B",path.join(__dirname,"window-edges.py"),String(process.pid)],
    {windowsHide:true,timeout:1800,maxBuffer:16384},(error,data)=>{
      if(error) return resolve([]);
      try {
        resolve(JSON.parse(data).map(([x,y,width,height])=>screen.screenToDipRect(null,{x,y,width,height})).filter(valid));
      } catch { resolve([]); }
    }));
}

// WorkArea omits taskbars, including a top or vertical dock. An occupied
// segment of a window's top edge is not a seat, even if the window is visible.
function surface(state, windows, seat) {
  const {area,anchor,bounds,cursor,peers}=state;
  if(!valid(area)||!bounds||!anchor||!cursor||peers.some(p=>!p)) return null;
  const left=anchor.x-bounds.left, right=bounds.right-anchor.x, height=bounds.bottom-bounds.top;
  if(!(left>0&&right>0&&height>0)) return null;
  const choices=[];
  for(const [i,r] of (seat?windows:[{...area,y:area.y+area.height-6}]).entries()) {
    if(!valid(r))continue;
    const min=Math.max(area.x+12,r.x)+left,max=Math.min(area.x+area.width-12,r.x+r.width)-right;
    const y=Math.round(r.y+(seat?height*.30:0));
    if(min>max||y-height<area.y+8||y>area.y+area.height)continue;
    for(const x of [Math.max(min,Math.min(max,anchor.x)),min,max,(min+max)/2]){
      if(seat&&windows.slice(0,i).some(f=>f.y<=r.y && f.y+f.height>=r.y && f.x<x+right&&f.x+f.width>x-left))continue;
      if(peers.some(p=>p.right>x-left-24&&p.left<x+right+24&&p.bottom>y-height&&p.top<y))continue;
      if(Math.abs(cursor.x-x)<Math.max(left,right)+30&&cursor.y>y-height-30&&cursor.y<y+30)continue;
      choices.push({x:Math.round(x),y,d:Math.hypot(x-anchor.x,y-anchor.y)});
    }
  }
  return choices.sort((a,b)=>a.d-b.d)[0]??null;
}
module.exports={surface,windowEdges};
