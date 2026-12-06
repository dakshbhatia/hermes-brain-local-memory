(function () {
  "use strict";
  const { React, fetchJSON } = window.__HERMES_PLUGIN_SDK__;
  const h = React.createElement;
  const api = "/api/plugins/brain-local-memory";
  const button = (label, click, extra = {}) =>
    h("button", {type: "button", className: "border rounded px-3 py-1.5", onClick: click, ...extra}, label);

  const speakerName = role => ({human:"You",assistant:"Hermes",archive_owner:"Archive owner",alfred:"Alfred"}[role] || "Unknown speaker");

  function Dialog({title, children, cancel}) {
    const ref = React.useRef(null);
    React.useEffect(() => {
      const dialog = ref.current;
      if (dialog && !dialog.open) dialog.showModal();
      return () => { if (dialog && dialog.open) dialog.close(); };
    }, []);
    return h("dialog", {ref, "aria-label":title, onCancel:cancel, className:"bg-background text-foreground",
      style:{position:"fixed", inset:0, margin:"auto", width:"min(92vw, 28rem)", maxHeight:"85vh",
        overflowY:"auto", padding:"1.5rem", border:"1px solid currentColor", borderRadius:8, lineHeight:1.55}},
      children);
  }

  function Panel({compact = false}) {
    const [state, setState] = React.useState(null);
    const [review, setReview] = React.useState("");
    const [rows, setRows] = React.useState([]);
    const [source, setSource] = React.useState(null);
    const [notice, setNotice] = React.useState("");
    const [typed, setTyped] = React.useState("");
    const [busy, setBusy] = React.useState(false);
    const [archive, setArchive] = React.useState(null);
    const chooser = React.useRef(null);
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
    async function chooseArchive(event) {
      const input = event.currentTarget;
      const file = input.files && input.files[0];
      input.value = "";
      if (!file || !state.include_replies) return;
      const {profile,generation} = state;
      try {
        if (file.size > 2*1024*1024) throw new Error();
        const bytes = await file.arrayBuffer();
        const messages = JSON.parse(new TextDecoder("utf-8",{fatal:true}).decode(bytes));
        if (!Array.isArray(messages) || messages.length === 0 || messages.length > 2000 ||
            messages.some(m => !m || Object.keys(m).sort().join(",") !== "content,role" ||
              !["user","assistant"].includes(m.role) || typeof m.content !== "string" || !m.content.trim())) throw new Error();
        setArchive({profile,generation,messages,file:file.name,owners:messages.filter(m=>m.role==="user").length});
        setNotice("");
      } catch { setArchive(null); setNotice("Choose one UTF-8 Alfred chat JSON file of up to 2 MiB with 1–2,000 messages."); }
    }
    async function importArchive() {
      if (busy || !archive) return;
      setBusy(true);
      try {
        const {profile,generation,messages} = archive;
        const result = await fetchJSON(api+"/import/alfred",{method:"POST",headers:{"Content-Type":"application/json"},
          body:JSON.stringify({profile,generation,messages})});
        setArchive(null);
        setNotice(result.added+" new Originals saved. "+result.count+" messages in this file are available for recall.");
        window.dispatchEvent(new Event("brain-local-memory-updated"));
      } catch { setArchive(null); setNotice("Could not confirm this import. Check the profile and file. Selecting the same file again reuses its Originals."); }
      finally { setBusy(false); }
    }
    async function open(ref) {
      ref = ref.trim().replace(/^⟨B-|^B-|⟩$/g, "");
      if (!/^[a-f0-9]{16}$/.test(ref)) { setNotice("Enter a Brain citation."); return; }
      try { setSource(await fetchJSON(api + "/original/" + ref)); setNotice(""); }
      catch { setSource(null); setNotice("This Original is unavailable in this profile."); }
    }
    if (!state) return compact ? null : h("p",{role:"status"},notice || "Opening local memory…");
    if (compact && state.enabled && state.include_replies) {
      const selected = new URLSearchParams(window.location.search).get("profile");
      const suffix = selected ? "?profile=" + encodeURIComponent(selected) : "";
      return h("a", {href:"./brain-local" + suffix, title:"Manage Brain Local Memory"}, "Brain memory is on");
    }
    if (archive) {
      return h(Dialog,{title:"Review Alfred chat",cancel:()=>setArchive(null)},
        h("h2",null,"Review Alfred chat"), h("p",null,archive.file),
        h("p",null,archive.owners+" messages from the archive owner and "+(archive.messages.length-archive.owners)+" messages from Alfred."),
        h("p",null,"Importing saves these Originals in this profile on this device. Relevant quotes can be sent to your configured model in later chats. These messages keep their archive speakers. Disabling memory stops their use until you select this file again. Erase local memory removes the copies."),
        h("div",{className:"flex gap-2 mt-3"},button("Import this chat",importArchive,{disabled:busy}),
          button("Cancel",()=>setArchive(null),{disabled:busy})));
    }
    if (review) {
      return h(Dialog,{title:review === "approve_conversation" ? "Add Brain" : "Erase local memory", cancel:()=>setReview("")},
        h("h2",{style:{fontSize:"1.25rem", fontWeight:600, marginBottom:"0.65rem"}},
          review === "approve_conversation" ? "Enable local memory for this profile?" : "Erase local memory?"),
        h("p",null,review === "approve_conversation"
          ? "Brain will save new eligible text you type and Hermes’s final visible text replies in your personal terminal chats on this device. Both speakers are labeled. Your configured model provider can see relevant quotes in later chats. You can disable memory or erase these copies here."
          : "This removes all Brain Local Memory copies for this profile and turns capture off. Hermes manages its own chat transcripts and model history separately."),
        h("div",{className:"flex gap-2 mt-3"},button(review === "approve_conversation" ? "Approve" : "Erase",() => act(review),{disabled:busy}),
          button("Cancel",() => setReview(""))), notice && h("p",{role:"status"},notice));
    }
    const add = button(state.enabled ? "Include Hermes replies" : "Add Brain",() => {setNotice("");setReview("approve_conversation");});
    if (compact) return add;
    return h("section",{className:"space-y-4 p-4"},h("h1",null,"Brain Local Memory"),
      h("p",null,(state.enabled ? (state.include_replies ? "Your messages and Hermes’s final replies are saved. " : "Only your messages are saved. ") : "Local memory is off. ") + state.count + " saved messages."),
      h("div",{className:"flex gap-2"},state.enabled ? button("Disable memory",() => act("disable"),{disabled:busy}) : add,
        state.enabled && !state.include_replies && add, (state.enabled || state.count > 0) && button("Erase local memory",() => setReview("erase"))),
      state.include_replies && h("div",null,
        h("input",{type:"file",accept:".json,application/json",hidden:true,ref:chooser,"aria-label":"Choose Alfred chat file",onChange:chooseArchive}),
        button("Import an Alfred chat",()=>chooser.current.click(),{disabled:busy})),
      (state.count > 0) && h("section",null,h("h2",null,"Open an Original"),
        h("input",{value:typed,"aria-label":"Brain citation",placeholder:"⟨B-…⟩",onChange:e=>setTyped(e.target.value)}),
        button("Open Original",()=>open(typed)),
        h("ul",null,rows.map(x=>h("li",{key:x.id},button("⟨B-"+x.id+"⟩ "+(speakerName(x.role)+": ")+x.preview,()=>open(x.id)))))),
      source && h("section",null,h("h2",null,speakerName(source.role)+" · Original ⟨B-"+source.id+"⟩"),source.origin==="alfred_chat" && h("p",null,"Imported Alfred chat · message "+(source.ordinal+1)),h("pre",{style:{whiteSpace:"pre-wrap"}},source.text),
        source.in_reply_to && button("Open the user’s message",()=>open(source.in_reply_to))),
      notice && h("p",{role:"status"},notice));
  }
  const registry = window.__HERMES_PLUGINS__;
  registry.register("brain-local-memory",Panel);
  registry.registerSlot("brain-local-memory","header-right",()=>h(Panel,{compact:true}));
})();
