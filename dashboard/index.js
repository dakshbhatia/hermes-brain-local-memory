(function () {
  "use strict";
  const { React, fetchJSON } = window.__HERMES_PLUGIN_SDK__;
  const h = React.createElement;
  const api = "/api/plugins/brain-local-memory";
  const button = (label, click, extra = {}) =>
    h("button", {type: "button", className: "border rounded px-3 py-1.5", onClick: click, ...extra}, label);

  function Panel({compact = false}) {
    const [state, setState] = React.useState(null);
    const [review, setReview] = React.useState("");
    const [rows, setRows] = React.useState([]);
    const [source, setSource] = React.useState(null);
    const [notice, setNotice] = React.useState("");
    const [typed, setTyped] = React.useState("");
    const [busy, setBusy] = React.useState(false);
    async function refresh() {
      const status = await fetchJSON(api + "/status");
      setState(status);
      if (!compact && status.count) setRows(await fetchJSON(api + "/recent"));
      else setRows([]);
    }
    React.useEffect(() => {
      const update = () => refresh().catch(() => setNotice("Hermes could not open local memory."));
      update();
      window.addEventListener("brain-local-memory-updated", update);
      return () => window.removeEventListener("brain-local-memory-updated", update);
    }, []);
    async function act(action) {
      if (busy) return;
      setBusy(true);
      try {
        const next = await fetchJSON(api + "/control/" + action, {
          method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({generation:state.generation})
        });
        setState(next); setReview(""); setSource(null); setNotice("");
        window.dispatchEvent(new Event("brain-local-memory-updated"));
      } catch { setNotice("The profile changed or the action failed. Check its current state."); await refresh(); }
      finally { setBusy(false); }
    }
    async function open(ref) {
      ref = ref.trim().replace(/^⟨B-|^B-|⟩$/g, "");
      if (!/^[a-f0-9]{16}$/.test(ref)) { setNotice("Enter a Brain citation."); return; }
      try { setSource(await fetchJSON(api + "/original/" + ref)); setNotice(""); }
      catch { setSource(null); setNotice("This Original is unavailable in this profile."); }
    }
    if (!state) return compact ? null : h("p",{role:"status"},notice || "Opening local memory…");
    if (compact && state.enabled) return null;
    if (review) {
      return h("section",{role:"dialog","aria-label":review === "approve" ? "Add Brain" : "Erase local memory",
        className:"fixed z-50 top-16 right-4 bg-background border rounded p-5 max-w-md shadow-lg"},
        h("h2",null,review === "approve" ? "Enable local memory for this profile?" : "Erase local memory?"),
        h("p",null,review === "approve"
          ? "Brain will save new messages you type in personal Hermes terminal chats on this device. Your configured model provider can see relevant quotes when you ask a later question. You can disable memory or erase these copies here."
          : "This removes all Brain Local Memory copies for this profile and turns capture off. Hermes manages its own chat transcripts and model history separately."),
        h("div",{className:"flex gap-2 mt-3"},button(review === "approve" ? "Approve" : "Erase",() => act(review),{disabled:busy}),
          button("Cancel",() => setReview(""))), notice && h("p",{role:"status"},notice));
    }
    const add = button("Add Brain",() => {setNotice("");setReview("approve");});
    if (compact) return add;
    return h("section",{className:"space-y-4 p-4"},h("h1",null,"Brain Local Memory"),
      h("p",null,(state.enabled ? "Local memory is on. " : "Local memory is off. ") + state.count + " saved messages."),
      h("div",{className:"flex gap-2"},state.enabled ? button("Disable memory",() => act("disable"),{disabled:busy}) : add,
        state.count > 0 && button("Erase local memory",() => setReview("erase"))),
      (state.count > 0) && h("section",null,h("h2",null,"Open an Original"),
        h("input",{value:typed,"aria-label":"Brain citation",placeholder:"⟨B-…⟩",onChange:e=>setTyped(e.target.value)}),
        button("Open Original",()=>open(typed)),
        h("ul",null,rows.map(x=>h("li",{key:x.id},button("⟨B-"+x.id+"⟩ "+x.preview,()=>open(x.id)))))),
      source && h("section",null,h("h2",null,"Original ⟨B-"+source.id+"⟩"),h("pre",{style:{whiteSpace:"pre-wrap"}},source.text)),
      notice && h("p",{role:"status"},notice));
  }
  const registry = window.__HERMES_PLUGINS__;
  registry.register("brain-local-memory",Panel);
  registry.registerSlot("brain-local-memory","header-right",()=>h(Panel,{compact:true}));
})();
