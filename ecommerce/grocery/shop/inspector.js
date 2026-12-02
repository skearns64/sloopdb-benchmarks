(() => {
  const url = new URL(location.href);
  const preference = "daybreak-inspector";
  let enabled = url.searchParams.get("inspect") === "1" || sessionStorage.getItem(preference) === "1";
  if (enabled) sessionStorage.setItem(preference, "1");
  const actions = [];
  const button = document.createElement("button");
  button.className = "inspect-trigger";
  button.type = "button";
  button.textContent = "Query inspector";
  button.setAttribute("aria-haspopup", "dialog");

  const panel = document.createElement("dialog");
  panel.className = "inspect-panel";
  panel.setAttribute("aria-labelledby", "inspect-title");
  panel.innerHTML = `
    <div class="inspect-head">
      <div><h2 id="inspect-title">SloopDB query inspector</h2><p>Live API calls, HTTP wall time, and previews of the returned results.</p></div>
      <form method="dialog"><button type="submit" aria-label="Close query inspector">×</button></form>
    </div>
    <div class="inspect-body">
      <div class="inspect-tools"><button type="button" data-capture></button><button type="button" data-clear>Clear</button></div>
      <div data-inspect-actions><p>Search, open an item, or advance the inventory demo to capture an action.</p></div>
    </div>`;

  const output = panel.querySelector("[data-inspect-actions]");
  const capture = panel.querySelector("[data-capture]");

  function refreshState() {
    button.dataset.capturing = String(enabled);
    capture.textContent = enabled ? "Pause capture" : "Resume capture";
    capture.setAttribute("aria-pressed", String(enabled));
  }

  function setCapture(value) {
    enabled = value;
    sessionStorage.setItem(preference, value ? "1" : "0");
    refreshState();
  }

  function node(tag, text, className = "") {
    const element = document.createElement(tag);
    if (className) element.className = className;
    element.textContent = text;
    return element;
  }

  function render() {
    if (!actions.length) {
      output.replaceChildren(node("p", "Search, open an item, or advance the inventory demo to capture an action."));
      return;
    }
    const groups = actions.map(action => {
      const group = document.createElement("details");
      group.className = "inspect-action";
      group.open = action === actions[0];
      group.append(node("summary", `${action.label} · ${action.calls.length} SloopDB calls`));
      if (!action.calls.length) group.append(node("p", "This action reused data already loaded from SloopDB."));
      action.calls.forEach((call, index) => {
        const details = document.createElement("details");
        details.className = "inspect-call";
        details.open = index === 0;
        const route = new URL(call.path).pathname;
        const rank = call.request?.rank?.mode;
        const purpose = rank === "vector" ? "Vector ranking"
          : rank === "text" ? "Keyword ranking"
          : call.request?.aggregations ? "Facets"
          : call.request?.patch ? "Inventory patch" : "";
        details.append(node("summary", [`${call.method} ${route}`, purpose, `${call.http_ms} ms`, call.status ?? "offline"].filter(Boolean).join(" · ")));
        const columns = document.createElement("div");
        columns.className = "inspect-columns";
        for (const [name, value] of [["Request", call.request], ["Response preview", call.response]]) {
          const section = document.createElement("section");
          section.append(node("h3", name), node("pre", JSON.stringify(value, null, 2)));
          columns.append(section);
        }
        details.append(columns);
        group.append(details);
      });
      return group;
    });
    output.replaceChildren(...groups);
  }

  button.onclick = () => {
    const activate = sessionStorage.getItem(preference) === null;
    if (activate) setCapture(true);
    panel.showModal();
    if (activate) window.dispatchEvent(new Event("daybreak:inspect"));
  };
  capture.onclick = () => {
    setCapture(!enabled);
    if (enabled) window.dispatchEvent(new Event("daybreak:inspect"));
  };
  panel.querySelector("[data-clear]").onclick = () => {
    actions.length = 0;
    render();
  };

  const mount = document.querySelector("[data-inspector-mount]") ?? document.body;
  mount.append(button);
  document.body.append(panel);
  refreshState();

  window.daybreakInspector = {
    options(init = {}) {
      if (!enabled) return init;
      const headers = new Headers(init.headers);
      headers.set("X-Daybreak-Inspect", "1");
      return {...init, headers};
    },
    accept(label, data) {
      if (!Array.isArray(data?.inspection)) return;
      actions.unshift({label, calls: data.inspection});
      actions.length = Math.min(actions.length, 6);
      render();
    }
  };
})();
