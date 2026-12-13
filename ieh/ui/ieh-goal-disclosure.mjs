/** Optional reader layout; knows nothing about Goal commands, permissions, or the feed. */
export function mountGoalDisclosure(root,{seatToggle=null,onClose=null}={}) {
  if(!root?.ownerDocument)throw new TypeError("Goal disclosure mount needs a DOM root");
  const d=root.ownerDocument,w=d.defaultView;
  if(seatToggle&&(seatToggle.ownerDocument!==d||seatToggle.localName!=="button"))
    throw new TypeError("Seat switcher must be the view’s existing button");
  if(onClose!==null&&typeof onClose!=="function")throw new TypeError("onClose must be a function");
  const narrow=w.matchMedia("(max-width:610px)");
  const details=d.createElement("details"),summary=d.createElement("summary"),body=d.createElement("div");
  details.className="ieh-gd-panel";summary.className="ieh-gd-toggle";body.className="ieh-gd-body";
  summary.textContent="目标详情";details.append(summary,body);
  const ownedClass=!root.classList.contains("ieh-gd-mount");
  root.classList.add("ieh-gd-mount");root.append(details);
  let openSeen=false,disposed=false;
  const railExpanded=()=>seatToggle?.getAttribute("aria-expanded")==="true";
  function close(focus=summary) {
    if(!details.open)return false;
    const inside=body.contains(d.activeElement);
    details.open=false;
    if(inside)focus?.focus({preventScroll:true});
    return true;
  }
  function reconcile() {
    if(narrow.matches&&railExpanded()) close(summary);
  }
  const watch=seatToggle&&new w.MutationObserver(reconcile);
  watch?.observe(seatToggle,{attributes:true,attributeFilter:["aria-expanded"]});
  // The summary is native. Enter/Space work as clicks; Tab reaches panel children
  // only while it is open. Closing the existing list is presentation only.
  function choose(e) {
    if(details.open||!narrow.matches||!railExpanded())return;
    seatToggle.click();
    if(railExpanded())e.preventDefault(); // fail closed if a different host doesn't collapse it
  }
  function toggled() {
    if(details.open&&narrow.matches&&railExpanded())close(summary);
    const open=details.open;
    if(openSeen&&!open)onClose?.();
    openSeen=open;
  }
  function escape(e) {
    if(e.defaultPrevented||e.key!=="Escape"||!details.open)return;
    e.preventDefault();close(summary);summary.focus({preventScroll:true});
  }
  summary.addEventListener("click",choose);
  details.addEventListener("toggle",toggled);
  details.addEventListener("keydown",escape);
  narrow.addEventListener("change",reconcile);
  return Object.freeze({content:body,close:()=>close(summary),destroy() {
    if(disposed)return;
    disposed=true;
    watch?.disconnect();narrow.removeEventListener("change",reconcile);
    summary.removeEventListener("click",choose);details.removeEventListener("toggle",toggled);
    details.removeEventListener("keydown",escape);details.remove();
    if(ownedClass)root.classList.remove("ieh-gd-mount");
  }});
}
