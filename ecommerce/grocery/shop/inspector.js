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
      <div><h2 id="inspect-title">SloopDB query inspector</h2><p>Run queries against Daybreak or inspect the storefront’s live API calls.</p></div>
      <form method="dialog"><button type="submit" aria-label="Close query inspector">×</button></form>
    </div>
    <div class="inspect-body">
      <div class="inspect-tabs" aria-label="Inspector views">
        <button type="button" data-inspect-tab="capture" aria-pressed="true">Captured calls</button>
        <button type="button" data-inspect-tab="runner" aria-pressed="false">Run queries</button>
      </div>
      <section data-inspect-page="capture">
        <div class="inspect-tools">
          <button type="button" data-capture></button><button type="button" data-clear>Clear</button>
          <label>Response view <select data-capture-view>
            <option value="json">Raw JSON</option><option value="markdown">Markdown</option><option value="rows">Rendered rows</option>
          </select></label>
        </div>
        <div data-inspect-actions><p>Search, open an item, or advance the inventory demo to capture an action.</p></div>
      </section>
      <section data-inspect-page="runner" hidden>
        <form class="inspect-query" data-query-form>
          <div class="inspect-controls">
            <label>Query mode <select name="mode">
              <option value="keyword">Keyword</option><option value="semantic">Semantic</option>
              <option value="agentic">Agentic search</option><option value="slq">SLQ</option>
            </select></label>
            <label data-search-input>Store <select name="store"></select></label>
            <label data-search-input>Row limit <input name="limit" type="number" min="1" max="50" value="15" required></label>
            <label>Response view <select name="view">
              <option value="rows">Rendered rows</option><option value="json">Raw JSON</option><option value="markdown">Markdown</option>
            </select></label>
          </div>
          <label data-search-input>Search text <textarea name="text" rows="3" maxlength="8192" required>plant based protein for tacos</textarea></label>
          <label data-slq-input hidden>SLQ query <textarea name="slq" rows="6" maxlength="8192" spellcheck="false" required disabled></textarea></label>
          <div class="inspect-controls">
            <button data-run type="submit" disabled>Run query</button><span data-query-scope></span>
          </div>
        </form>
        <p class="inspect-query-status" data-query-status role="status"></p>
        <div data-query-result aria-label="Query results"></div>
      </section>
    </div>`;

  const output = panel.querySelector("[data-inspect-actions]");
  const capture = panel.querySelector("[data-capture]");
  const captureView = panel.querySelector("[data-capture-view]");
  const form = panel.querySelector("[data-query-form]");
  const inputs = form.elements;
  const run = panel.querySelector("[data-run]");
  const status = panel.querySelector("[data-query-status]");
  const result = panel.querySelector("[data-query-result]");
  let configuration;
  let lastRun;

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

  function isRecord(value) {
    return value !== null && typeof value === "object" && !Array.isArray(value);
  }

  function rowSets(value) {
    const sets = [];
    const add = (title, records, project = row => row) => {
      if (Array.isArray(records)) sets.push([title, records.filter(isRecord).map(project)]);
    };
    add("Rows", Array.isArray(value) ? value : value?.rows);
    add("Hits", value?.hits, hit => ({id: hit.id, ...hit.fields, ...hit.meta}));
    add("Groups", value?.groups);
    add("Evidence", value?.results, hit => ({
      rank: hit.rank, id: hit.id, ...hit.metadata, score: hit.score,
      snippets: Array.isArray(hit.snippets) ? hit.snippets.map(item => item.text).filter(Boolean).join("\n") : hit.snippets
    }));
    const aggregate = value?.aggregates;
    if (Array.isArray(aggregate?.metrics?.[0])) {
      const keys = [...aggregate.group_names, ...aggregate.metric_names];
      const columns = [...aggregate.groups, ...aggregate.metrics];
      add("Aggregates", aggregate.metrics[0].map((_, row) =>
        Object.fromEntries(keys.map((key, index) => [key, columns[index][row]]))
      ));
    }
    for (const [name, terms] of Object.entries(value?.aggregations?.terms ?? {})) {
      if (Array.isArray(terms?.buckets)) add(name, terms.buckets);
    }
    return sets;
  }

  function cell(value) {
    if (value == null) return "";
    return typeof value === "object" ? JSON.stringify(value) : String(value);
  }

  function markdownCell(value) {
    return cell(value).replaceAll("\\", "\\\\").replaceAll("|", "\\|").replace(/\r?\n/g, " ");
  }

  function responseView(value, view) {
    if (typeof value === "string" && view === "markdown") return node("pre", value, "inspect-markdown");
    if (view === "json") return node("pre", JSON.stringify(value, null, 2));
    const sets = rowSets(value);
    if (!sets.length) {
      const json = JSON.stringify(value, null, 2);
      return view === "markdown"
        ? node("pre", "    " + json.replaceAll("\n", "\n    "), "inspect-markdown")
        : node("pre", json);
    }
    const blocks = node("div", "", "inspect-tables");
    for (const [label, rows] of sets) {
      const columns = [...new Set(rows.flatMap(row => Object.keys(row)))];
      if (view === "markdown") {
        const lines = columns.length ? [
          "| " + columns.map(markdownCell).join(" | ") + " |",
          "| " + columns.map(() => "---").join(" | ") + " |",
          ...rows.map(row => "| " + columns.map(key => markdownCell(row[key])).join(" | ") + " |")
        ] : ["No rows"];
        blocks.append(node("pre", ["## " + label, "", ...lines].join("\n"), "inspect-markdown"));
      } else if (!columns.length) {
        blocks.append(node("p", label + " · No rows"));
      } else {
        const table = node("table", "");
        table.append(node("caption", label + " · " + rows.length.toLocaleString()));
        const header = table.createTHead().insertRow();
        columns.forEach(key => {
          const heading = node("th", key);
          heading.scope = "col";
          header.append(heading);
        });
        const body = table.createTBody();
        rows.forEach(row => {
          const line = body.insertRow();
          columns.forEach(key => line.append(node("td", cell(row[key]))));
        });
        const scroll = node("div", "", "inspect-table-scroll");
        scroll.tabIndex = 0;
        scroll.append(table);
        blocks.append(scroll);
      }
    }
    return blocks;
  }

  function callDetails(call, index, view) {
    const details = node("details", "", "inspect-call");
    details.open = index === 0;
    const route = new URL(call.path).pathname;
    const rank = call.request?.rank?.mode;
    const purpose = rank === "vector" ? "Vector ranking"
      : rank === "text" ? "Keyword ranking"
      : route.endsWith("/agent/search") ? "Agentic search"
      : route.endsWith(":slq") ? "SLQ"
      : call.request?.aggregations ? "Facets"
      : call.request?.patch ? "Inventory patch" : "";
    details.append(node("summary", [call.method + " " + route, purpose, call.http_ms + " ms", call.status ?? "offline"].filter(Boolean).join(" · ")));
    const columns = node("div", "", "inspect-columns");
    const request = node("section", "");
    request.append(node("h3", "Request"), node("pre", JSON.stringify(call.request, null, 2)));
    const response = node("section", "");
    response.append(node("h3", "Response preview"), responseView(call.response, view));
    columns.append(request, response);
    details.append(columns);
    return details;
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
      action.calls.forEach((call, index) => group.append(callDetails(call, index, captureView.value)));
      return group;
    });
    output.replaceChildren(...groups);
  }

  function changeMode() {
    const slq = inputs.mode.value === "slq";
    form.querySelectorAll("[data-search-input]").forEach(group => { group.hidden = slq; });
    form.querySelector("[data-slq-input]").hidden = !slq;
    inputs.text.disabled = inputs.limit.disabled = inputs.store.disabled = slq;
    inputs.slq.disabled = !slq;
  }

  async function configureRunner() {
    status.textContent = "Loading query runner…";
    const response = await fetch("/api/inspector/meta");
    if (!response.ok) throw new Error("Could not load the Daybreak query settings.");
    const meta = await response.json();
    const stores = meta.stores.map(store => new Option(store.name, store.id));
    inputs.store.replaceChildren(...stores);
    const activeStore = document.querySelector("#store")?.value ?? JSON.parse(localStorage.getItem("daybreak-store"));
    inputs.store.value = meta.stores.some(store => store.id === activeStore) ? activeStore : meta.default_store;
    inputs.mode.querySelector('[value="semantic"]').disabled = !meta.semantic;
    inputs.slq.value = [
      "FROM " + JSON.stringify(meta.namespace),
      "| WHERE store == " + JSON.stringify(inputs.store.value),
      "| STATS products = count() BY department",
      "| SORT products DESC",
      "| LIMIT 12"
    ].join("\n");
    panel.querySelector("[data-query-scope]").textContent = meta.namespace;
    status.textContent = "";
    run.disabled = false;
  }

  const tabs = [...panel.querySelectorAll("[data-inspect-tab]")];
  function selectPage(page) {
    tabs.forEach(tab => tab.setAttribute("aria-pressed", String(page === tab.dataset.inspectTab)));
    panel.querySelectorAll("[data-inspect-page]").forEach(section => {
      section.hidden = page !== section.dataset.inspectPage;
    });
    if (page === "runner" && !configuration) {
      configuration = configureRunner().catch(error => {
        status.textContent = error.message;
        configuration = undefined;
      });
    }
  }

  function drawResult(payload, view, format) {
    const calls = payload.inspection ?? [];
    const source = view === "markdown" ? (format === "markdown" ? "SloopDB Markdown" : "Markdown from JSON") : "";
    status.textContent = payload.error ?? [lastRun.label, source, ...calls.map(call => call.http_ms + " ms")].filter(Boolean).join(" · ");
    result.replaceChildren();
    if (!payload.error) result.append(responseView(payload.result, view));
    if (calls.length) {
      const trace = node("details", "", "inspect-run-trace");
      trace.append(node("summary", calls.length + " SloopDB " + (calls.length === 1 ? "call" : "calls")));
      calls.forEach((call, index) => trace.append(callDetails(call, index, view)));
      result.append(trace);
    }
  }

  async function showResult() {
    const view = inputs.view.value;
    const format = lastRun.request.mode === "agentic" && view === "markdown" ? "markdown" : "json";
    if (lastRun.responses.has(format)) {
      drawResult(lastRun.responses.get(format), view, format);
      return;
    }
    run.disabled = inputs.view.disabled = true;
    status.textContent = "Running " + lastRun.label + "…";
    result.replaceChildren();
    try {
      const response = await fetch("/api/inspector/query", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({...lastRun.request, format})
      });
      const payload = await response.json();
      if (response.ok) lastRun.responses.set(format, payload);
      drawResult(payload, view, format);
    } catch {
      status.textContent = "The query runner could not reach the server.";
    } finally {
      run.disabled = inputs.view.disabled = false;
    }
  }

  tabs.forEach(tab => tab.addEventListener("click", () => selectPage(tab.dataset.inspectTab)));
  captureView.addEventListener("change", render);
  inputs.mode.addEventListener("change", changeMode);
  inputs.view.addEventListener("change", () => { if (lastRun) showResult(); });
  form.addEventListener("keydown", event => {
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey) && !run.disabled) {
      event.preventDefault();
      form.requestSubmit();
    }
  });
  form.addEventListener("submit", event => {
    event.preventDefault();
    if (run.disabled) return;
    const mode = inputs.mode.value;
    const text = (mode === "slq" ? inputs.slq : inputs.text).value;
    lastRun = {
      request: {mode, text, store: inputs.store.value, limit: inputs.limit.valueAsNumber},
      label: inputs.mode.selectedOptions[0].text,
      responses: new Map()
    };
    showResult();
  });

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
  if (url.searchParams.get("inspector") === "run") {
    panel.showModal();
    selectPage("runner");
  }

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
