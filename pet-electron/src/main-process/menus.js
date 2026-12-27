const { Menu } = require("electron");

function nativeMenu(entries, actions) {
  const groups = new Map();
  for (const {group, label, id, idle} of entries) {
    if (!groups.has(group)) groups.set(group, []);
    groups.get(group).push({ label: idle ? label + "（原生待機）" : label, click: () => actions.native(id) });
  }
  return [
    ...Array.from(groups, ([label, submenu]) => ({label, submenu})),
    {type:"separator"},
    {label:"結束試用", click: () => actions.native("")}
  ];
}

function performanceMenu(state, actions) {
  const previews = [
    ["doze", "打瞌睡"], ["hum", "哼歌"], ["ponder", "沉思"],
    ["sleep", "小睡"], ["peek", "偷看"], ["bright", "開心"],
    ["bored", "無聊"], ["dream", "放空"], ["wake", "驚醒"]
  ];
  return [
    { label: "自然待機", type: "checkbox", checked: state.petIdle, click: actions.toggleIdle },
    { label: "特效", type: "checkbox", checked: state.petEffects, click: actions.toggleEffects },
    { label: "偶爾在附近移動", type: "checkbox", checked: state.petExplore, click: actions.toggleExplore },
    { type: "separator" },
    ...previews.map(([beat, label]) => ({ label, click: () => actions.preview(beat) }))
  ];
}

function vrmMenu(state, actions) {
  const items = require("../vrm-actions.json");
  const play = (id,label) => ({label,click:()=>actions.vrmAction(id)});
  const group = (label,first,next) => {
    const start = items.findIndex(item => item.id === first);
    const end = next ? items.findIndex(item => item.id === next) : items.length;
    return {label,submenu:items.slice(start,end).map(item=>play(item.id,item.label))};
  };
  return [
    {label:"自然反應",type:"checkbox",checked:state.petIdle,click:actions.toggleIdle},
    {label:"偶爾在附近移動",type:"checkbox",checked:state.petExplore,click:actions.toggleExplore},
    play("floor","移到工作區底部"),play("travel","在桌面走幾步"),play("windowSeat","坐到附近視窗上緣"),
    {type:"separator"},group("待機與生活","idle","wave"),group("交流與情緒","wave","walkStart"),
    group("移動與跳躍","walkStart","squat"),group("姿勢與過渡","squat"),
    {type:"separator"},play("idle","回到站姿")
  ];
}

function createPetContextMenu(state, actions) {
  return Menu.buildFromTemplate([
    { label: "停止桌寵音效", click: actions.interruptOutput },
    { type: "separator" },
    { label: state.forceIgnoreMouse ? "關閉滑鼠穿透" : "開啟滑鼠穿透", click: actions.toggleIgnoreMouse },
    { label: "遊戲模式", type: "checkbox", checked: Boolean(state.petGameMode), click: actions.toggleGameMode },
    ...(actions.avatars ? [{ label: "桌寵外觀", submenu: actions.avatars }] : []),
    ...(state.native?.length ? [{label:"模型原生演出", submenu:nativeMenu(state.native, actions)}] : []),
    ...(state.vrm ? [{ label: "VRM 動作", submenu: vrmMenu(state, actions) }] : []),
    ...(state.canPerform ? [{ label: "Live2D 演出", submenu: performanceMenu(state, actions) }] : []),
    { label: "移到下一個螢幕", click: actions.moveNextDisplay },
    ...(actions.arrange ? [{ label: "與同伴並排", click: actions.arrange }] : []),
    ...(actions.undoPlacement ? [{ label: "還原上次排列前的位置", click: actions.undoPlacement }] : []),
    { label: "重置桌寵位置", click: actions.resetPosition },
    { label: "重新載入桌寵", click: actions.reloadFrontend },
    { type: "separator" },
    { label: "隱藏桌寵", click: actions.hidePet }
  ]);
}
module.exports = { createPetContextMenu };
