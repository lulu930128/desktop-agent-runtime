export function el<K extends keyof HTMLElementTagNameMap>(tag: K, text = "", cls = "") {
  const n = document.createElement(tag);
  if (text) n.textContent = text;
  if (cls) n.className = cls;
  return n;
}
export function button(title:string, run:()=>unknown, cls="") {
  const n = el("button", title, cls);
  n.type = "button"; n.onclick = () => { void run(); };
  return n;
}
export function choice(label:string, values:Record<string,string>, value:string) {
  const node = el("select");
  node.setAttribute("aria-label",label);
  for (const [id, title] of Object.entries(values)) node.add(new Option(title, id));
  node.value = value;
  return node;
}
export function tick(title:string, checked=false) {
  const node = el("label","", "rd-check");
  const input = el("input"); input.type = "checkbox"; input.checked = checked;
  node.append(input, document.createTextNode(title));
  return {node, input};
}
export function date(t:number) {
  return new Date(t).toLocaleString("zh-TW",{month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit",hour12:false});
}
