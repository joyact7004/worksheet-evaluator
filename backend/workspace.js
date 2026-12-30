/* Shared staff navigation. The same controls move into the mobile dialog. */
(() => {
  const host = document.querySelector("[data-workspace-nav]");
  if (!host) return;
  const path = location.pathname;
  const teacher = path.startsWith("/teacher");
  const paths = {
    book: "M3 4.5C6 3.5 9 4 12 6c3-2 6-2.5 9-1.5v14c-3-1-6-.5-9 1.5-3-2-6-2.5-9-1.5z M12 6v14",
    courses: "M3 6l9-4 9 4-9 4z M6 9v6c4 3 8 3 12 0V9 M21 7v7",
    teachers: "M4 4h16v11h-6 M8 18l-3 3 M16 18l3 3 M12 15v5 M9 11l3-3 3 2 2-3",
    students: "M15 20v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2 M18 14a4 4 0 0 1 3 4v2 M12.5 7a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0 M16 4a3.5 3.5 0 0 1 0 7",
    review: "M12 4H5v16h13v-7 M9 10h3 M9 14h2 M14 7l2 2 5-5",
    lab: "M9 3h6 M10 3v6L4.5 18a2 2 0 0 0 1.8 3h11.4a2 2 0 0 0 1.8-3L14 9V3 M8 15h8",
    tests: "M8 4h10a1 1 0 0 1 1 1v15H6V5a1 1 0 0 1 1-1 M9 3h6v3H9z M9 11h7 M9 15h5",
    logout: "M11 4H4v16h7 M9 12h12 M17 8l4 4-4 4",
    menu: "M3 6h18 M3 12h18 M3 18h18", close: "M5 5l14 14 M19 5L5 19"
  };
  function element(tag, cls, text) {
    const item = document.createElement(tag);
    if (cls) item.className = cls;
    if (text) item.textContent = text;
    return item;
  }
  function icon(name) {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg"), shape = document.createElementNS(ns, "path");
    svg.setAttribute("viewBox","0 0 24 24"); svg.setAttribute("aria-hidden","true");
    shape.setAttribute("d", paths[name]); svg.append(shape);
    return svg;
  }
  const brand = element("div", "ws-brand"), mark = element("span", "ws-mark");
  mark.append(icon("book"));
  const identity = element("div", "ws-brand-name", "ALC Learn");
  identity.append(element("span", "", teacher ? "Teacher workspace" : "Admin workspace"));
  brand.append(mark, identity);
  const sidebar = element("div","ws-rail"), groups = element("div","ws-groups");
  const destinations = [];
  function group(label, links) {
    const nav = element("nav", "ws-nav");
    nav.setAttribute("aria-label", label);
    nav.append(element("p", "ws-nav-label", label));
    for (const [href, title, symbol] of links) {
      const link = element("a", "ws-item");
      link.href = href; link.append(icon(symbol), document.createTextNode(title));
      destinations.push(link); nav.append(link);
    }
    groups.append(nav);
  }
  if (teacher) {
    group("Teaching", [["/teacher","Review queue","review"],["/teacher/tests","Tests & rubrics","tests"]]);
  } else {
    group("School management", [["/lab/school#courses","Courses","courses"],["/lab/school#teachers","Teachers","teachers"],
      ["/lab/school#students","Student roster","students"],["/lab/school#roll-review","Roll review","review"]]);
    group("Evaluation", [["/lab","Worksheet lab","lab"]]);
  }
  const local = host.querySelector("[data-section-nav]");
  if (local) groups.append(local);
  const exit = element("button","ws-item ws-logout","Sign out");
  exit.type="button"; exit.prepend(icon("logout"));
  const status = element("p","ws-error"); status.setAttribute("role","alert"); status.hidden=true;
  exit.onclick = async () => {
    exit.disabled=true; status.hidden=true;
    try {
      const result = teacher ? await fetch("/teacher/web/logout",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"})
        : await fetch("/auth/logout",{method:"POST",headers:{Authorization:"Bearer "+(sessionStorage.getItem("alc.lab.token")||"")}});
      if (!result.ok && result.status!==401) throw Error();
      if (!teacher) sessionStorage.removeItem("alc.lab.token");
      location.replace(teacher ? "/" : "/lab");
    } catch {status.textContent="Could not sign out. Try again."; status.hidden=false; exit.disabled=false;}
  };
  const footer=element("div","ws-rail-footer"); footer.append(status,exit);
  sidebar.append(brand,groups,footer); host.append(sidebar);
  function highlight() {
    for (const link of destinations) {
      const samePage=link.pathname===path || (link.pathname==="/teacher" && path.startsWith("/teacher/review/"));
      const active=samePage && (!link.hash || link.hash===(location.hash||"#courses"));
      if (active) link.setAttribute("aria-current","page"); else link.removeAttribute("aria-current");
    }
  }
  highlight(); window.addEventListener("hashchange",highlight);
  const bar=element("div","ws-mobile"), toggle=element("button","ws-menu","Menu");
  toggle.type="button"; toggle.prepend(icon("menu"));
  const mobileBrand=element("strong","","ALC Learn"); bar.append(toggle,mobileBrand);
  const drawer=element("dialog","ws-drawer"); drawer.id="workspace-menu";drawer.setAttribute("aria-label","Workspace menu");
  const close=element("button","ws-close");close.type="button";close.setAttribute("aria-label","Close menu");close.append(icon("close"));
  toggle.setAttribute("aria-controls",drawer.id);toggle.setAttribute("aria-expanded","false");
  drawer.append(close);host.before(bar,drawer);
  const compact=matchMedia("(max-width: 800px)");
  function position() {
    if (!compact.matches && drawer.open) drawer.close();
    (compact.matches ? drawer : host).append(sidebar);
  }
  position();compact.addEventListener("change",position);
  toggle.onclick=()=>{drawer.showModal();toggle.setAttribute("aria-expanded","true");};
  drawer.onclose=()=>toggle.setAttribute("aria-expanded","false");
  close.onclick=()=>drawer.close();
  drawer.addEventListener("click", e=>{
    if(e.target===drawer || e.target.closest(".ws-nav a, [data-section-nav] button")) drawer.close();
  },true);
})();
