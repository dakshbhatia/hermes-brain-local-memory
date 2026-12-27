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
      const query = new URLSearchParams(window.location.search);
      const selected = query.get("original");
      const scope = query.get("scope");
      if (!compact && /^[a-f0-9]{16}$/.test(selected || "") && /^[a-f0-9]{64}$/.test(scope || "")) {
        open(selected, scope);
      }
      window.addEventListener("brain-local-memory-updated", update);
      return () => window.removeEventListener("brain-local-memory-updated", update);
    }, []);
    async function act(action, decision = state) {
      if (busy) return;
      setBusy(true);
      try {
        const next = await fetchJSON(api + "/control/" + action, {
          method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({generation:decision.generation, profile:decision.profile, ref:decision.original?.id, reviewed_route:decision.observed_route, share_usage:decision.share_usage})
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
      const {profile,generation,observed_route:reviewed_route} = state;
      try {
        if (file.size > 2*1024*1024) throw new Error();
        const bytes = await file.arrayBuffer();
        const messages = JSON.parse(new TextDecoder("utf-8",{fatal:true}).decode(bytes));
        if (!Array.isArray(messages) || messages.length === 0 || messages.length > 2000 ||
            messages.some(m => !m || Object.keys(m).sort().join(",") !== "content,role" ||
              !["user","assistant"].includes(m.role) || typeof m.content !== "string" || !m.content.trim())) throw new Error();
        setArchive({profile,generation,reviewed_route,messages,file:file.name,owners:messages.filter(m=>m.role==="user").length});
        setNotice("");
      } catch { setArchive(null); setNotice("Choose one UTF-8 Alfred chat JSON file of up to 2 MiB with 1–2,000 messages."); }
    }
    async function importArchive() {
      if (busy || !archive) return;
      setBusy(true);
      try {
        const {profile,generation,reviewed_route,messages} = archive;
        const result = await fetchJSON(api+"/import/alfred",{method:"POST",headers:{"Content-Type":"application/json"},
          body:JSON.stringify({profile,generation,reviewed_route,messages})});
        setArchive(null);
        setNotice(result.added+" new Originals saved. "+result.count+" messages in this file are available for recall.");
        window.dispatchEvent(new Event("brain-local-memory-updated"));
      } catch { setArchive(null); setNotice("Could not confirm this import. Check the profile and file. Selecting the same file again reuses its Originals."); }
      finally { setBusy(false); }
    }
    async function exportOriginals() {
      setBusy(true);
      try {
        const data = await fetchJSON(api + "/export");
        const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], {type:"application/json"}));
        const link = document.createElement("a");
        link.href = url;
        link.download = "hermes-brain-originals.json";
        link.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      } catch { setNotice("Hermes could not export the Originals."); }
      finally { setBusy(false); }
    }
    function reviewAction(action) {
      setNotice("");
      const offer = action === "approve_conversation" && state.offer_usage &&
        navigator.doNotTrack !== "1" && !navigator.globalPrivacyControl;
      setReview({action, original:action === "erase_one" ? source : undefined, share_usage:offer ? false : undefined, generation:state.generation, profile:state.profile, observed_route:state.observed_route});
    }
    async function open(ref, scope = state?.profile) {
      ref = ref.trim().replace(/^⟨B-|^B-|⟩$/g, "");
      if (!/^[a-f0-9]{16}$/.test(ref)) { setNotice("Enter a Brain citation."); return; }
      if (!scope || !/^[a-f0-9]{64}$/.test(scope)) { setNotice("Select the originating Hermes profile."); return; }
      try { setSource(await fetchJSON(api + "/original/" + ref + "?scope=" + encodeURIComponent(scope))); setNotice(""); }
      catch { setSource(null); setNotice("Select the Hermes profile where you received this citation. Erased Originals are unavailable."); }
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
        h("p",null,"Import these messages into local memory for " + archive.reviewed_route + ". Chat can cite matching Originals. You can read their words in this dashboard. Disabling memory stops their use until you select this file again."),
        h("div",{className:"flex gap-2 mt-3"},button("Import this chat",importArchive,{disabled:busy}),
          button("Cancel",()=>setArchive(null),{disabled:busy})));
    }
    if (review && review.action === "erase_one") {
      return h(Dialog,{title:"Erase this Original",cancel:()=>setReview("")},
        h("h2",null,"Erase Original ⟨B-"+review.original.id+"⟩ from Brain Local Memory?"),
        h("pre",{style:{whiteSpace:"pre-wrap"}},review.original.text),
        h("p",null,"A saved reply that repeats your words can still come up in recall."),
        button("Erase",()=>act(review.action, review),{disabled:busy}),
        button("Cancel",()=>setReview("")),notice && h("p",{role:"status"},notice));
    }
    if (review) {
      return h(Dialog,{title:review.action === "approve_conversation" ? "Add Brain" : "Erase local memory", cancel:()=>setReview("")},
        h("h2",{style:{fontSize:"1.25rem", fontWeight:600, marginBottom:"0.65rem"}},
          review.action === "approve_conversation" ? "Enable local memory for this profile?" : "Erase local memory?"),
        review.action === "approve_conversation" && h("p",null,h("strong",null,"Hermes via "),review.observed_route),
        h("p",null,review.action === "approve_conversation"
          ? "Save your new personal terminal messages and Hermes’s final replies on this device for the provider and endpoint above. Later chats on that route can show citations. The original words open in this dashboard. A different or unknown route pauses capture and recall until you review it."
          : "This removes all Brain Local Memory copies for this profile and turns capture off. Hermes manages its own chat transcripts and model history separately."),
        review.share_usage !== undefined && h("label",{className:"block mt-3"},
          h("input",{type:"checkbox", checked:review.share_usage,
            onChange:e => setReview({...review, share_usage:e.target.checked})}),
          " Share Hermes usage counts with brain.new for this OS account (optional)",
          h("small",{className:"block"},"New US personal setups only. Counts include setup source, OS family, saves, recalls and returns on days 1, 3, 7, 14 and 30. No text or device ID. Hosting sees your IP. Stop anytime in Brain Local Memory.")),
        h("div",{className:"flex gap-2 mt-3"},button(review.action === "approve_conversation" ? "Approve" : "Erase",() => act(review.action, review),{disabled:busy}),
          button("Cancel",() => setReview(""))), notice && h("p",{role:"status"},notice));
    }
    const add = button(state.enabled ? "Include Hermes replies" : "Add Brain",() => {
      if (!state.observed_route) {
        setNotice("Send one message in a personal Hermes terminal chat, then refresh to review its provider and endpoint.");
        return;
      }
      reviewAction("approve_conversation");
    });
    if (compact) return h(React.Fragment,null,add,notice && h("p",{role:"status"},notice));
    return h("section",{className:"space-y-4 p-4"},h("h1",null,"Brain Local Memory"),
      h("p",null,(state.enabled ? (state.include_replies ? "Your messages and Hermes’s final replies are saved. " : "Only your messages are saved. ") : "Local memory is off. ") + state.count + " saved messages."),
      state.sharing && button("Stop sharing usage counts",() => act("stop_usage"),{disabled:busy}),
      state.observed_route && h("p",null,"Last observed Hermes route: " + state.observed_route),
      h("div",{className:"flex gap-2"},state.enabled ? button("Disable memory",() => act("disable"),{disabled:busy}) : add,
        state.enabled && !state.include_replies && add, (state.enabled || state.count > 0) && button("Erase local memory",() => reviewAction("erase"))),
      state.include_replies && h("div",null,
        h("input",{type:"file",accept:".json,application/json",hidden:true,ref:chooser,"aria-label":"Choose Alfred chat file",onChange:chooseArchive}),
        button("Import an Alfred chat",()=>chooser.current.click(),{disabled:busy})),
      state.count > 0 && button("Export Originals",exportOriginals,{disabled:busy}),
      (state.count > 0) && h("section",null,h("h2",null,"Open an Original"),
        h("input",{value:typed,"aria-label":"Brain citation",placeholder:"⟨B-…⟩",onChange:e=>setTyped(e.target.value)}),
        button("Open Original",()=>open(typed)),
        h("ul",null,rows.map(x=>h("li",{key:x.id},button("⟨B-"+x.id+"⟩ "+(speakerName(x.role)+": ")+x.preview,()=>open(x.id)))))),
      source && h("section",null,h("h2",null,speakerName(source.role)+" · Original ⟨B-"+source.id+"⟩"),source.origin==="alfred_chat" && h("p",null,"Imported Alfred chat · message "+(source.ordinal+1)),h("pre",{style:{whiteSpace:"pre-wrap"}},source.text),
        button("Erase this Original",()=>reviewAction("erase_one"),{disabled:busy}),
        source.in_reply_to && button("Open the user’s message",()=>open(source.in_reply_to))),
      notice && h("p",{role:"status"},notice));
  }
  const registry = window.__HERMES_PLUGINS__;
  registry.register("brain-local-memory",Panel);
  registry.registerSlot("brain-local-memory","header-right",()=>h(Panel,{compact:true}));
})();
