"use strict";

const $ = (selector, root = document) => root.querySelector(selector);
const main = $("#main");
const panel = $("#panel");
const panelContent = $("#panel-content");
const searchInput = $("#search-input");
const searchMode = $("#search-mode");
const suggestions = $("#suggestions");
const path = "/shop/";
const money = new Intl.NumberFormat("en-US", {style: "currency", currency: "USD"});
const escape = value => String(value ?? "").replace(/[&<>"']/g, character => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
})[character]);
const price = cents => money.format(cents / 100);
const icon = name => `<svg aria-hidden="true"><use href="#${name}"/></svg>`;

function read(key, fallback) {
  try {
    return JSON.parse(localStorage.getItem("daybreak-" + key)) ?? fallback;
  } catch {
    return fallback;
  }
}

function save(key, value) {
  try {
    localStorage.setItem("daybreak-" + key, JSON.stringify(value));
  } catch {
    // The current session still works when browser storage is unavailable.
  }
}

let meta;
let store = read("store", "");
const basket = read("basket", {});
const products = new Map();
let mode = "";
let request;
let basketRequest;
let currentFacets = {};
const expandedFacets = new Set();
let choice = -1;
let suggestTimer;
let suggestRequest;
let params = new URLSearchParams(location.search);
let searchPreference = "keyword";
panel.setAttribute("aria-labelledby", "panel-title");

function link(values = {}) {
  const search = new URLSearchParams(values).toString();
  return search ? `${path}?${search}` : path;
}

const browse = (values = {}) => link({view: "browse", ...values});
const productLink = id => link({product: id});
const cart = () => basket[store] ?? {};
const currentStore = () => meta?.stores.find(item => item.id === store);
const itemCount = () => Object.values(cart()).reduce((total, line) => total + line.quantity, 0);

async function api(endpoint, query, signal) {
  const url = `/api/shop/${endpoint}${query ? "?" + new URLSearchParams(query) : ""}`;
  const response = await fetch(url, daybreakInspector.options({signal}));
  if (!response.ok) throw new Error(`Request failed (${response.status})`);
  const data = await response.json();
  daybreakInspector.accept(endpoint + (query ? " · " + new URLSearchParams(query) : ""), data);
  return data;
}

function navigate(url, scroll = true) {
  history.pushState({}, "", url);
  draw(scroll);
}

function modify(mutator, scroll = false) {
  const next = new URLSearchParams(params);
  next.set("view", "browse");
  next.delete("product");
  next.delete("page");
  mutator(next);
  navigate(link(next), scroll);
}

function state(title, description = "", action = "") {
  return `<div class="state"><strong>${escape(title)}</strong>${description ? `<p>${escape(description)}</p>` : ""}${action}</div>`;
}

const retry = '<button class="soft-button" data-retry>Try again</button>';

function renderNavigation() {
  const categories = meta.departments;
  $("#aisle-links").innerHTML = [
    ["Shop all", browse()],
    ["Deals", browse({sale: "1"})],
    ...categories.map(row => [row.name, browse({department: row.name})])
  ].map(([name, url]) => {
    const active = params.has("view") && location.pathname + location.search === url;
    return `<a href="${escape(url)}" data-route${name === "Deals" ? ' class="sale-link"' : ""}${active ? ' aria-current="page"' : ""}>${escape(name)}</a>`;
  }).join("");
  $("#store-name").textContent = currentStore()?.name ?? "Daybreak Market";
  const count = itemCount();
  $("#basket-count").textContent = count;
  $("#basket-button").setAttribute("aria-label", `Basket, ${count} ${count === 1 ? "item" : "items"}`);
}

function remember(items) {
  items.forEach(product => products.set(product.id, product));
}

function quantityControl(product, detail = false) {
  const quantity = cart()[product.id]?.quantity ?? 0;
  if (!product.available && !quantity) return '<span class="muted">Out of stock</span>';
  const id = escape(product.id);
  const name = escape(product.title);
  const increase = quantity >= product.available ? " disabled" : "";
  if (quantity) {
    return `<span class="quantity"><button data-change="-1" data-id="${id}" aria-label="Remove one ${name}">${icon("minus")}</button><span aria-label="Quantity">${quantity}</span><button data-change="1" data-id="${id}" aria-label="Add one ${name}"${increase}>${icon("plus")}</button></span>`;
  }
  return `<button class="product-add" data-change="1" data-id="${id}" aria-label="Add ${name} to basket">${icon("plus")}${detail ? "Add to basket" : ""}</button>`;
}

function productPrice(product) {
  const listPrice = product.list_cents > product.price_cents ? `<del>${price(product.list_cents)}</del>` : "";
  return `<span class="price">${price(product.price_cents)}${listPrice}</span>`;
}

function isAislePhoto(url) {
  return /^\/shop\/assets\/[a-z-]+\.webp$/.test(url ?? "");
}

function productImage(product, {alt = "", lazy = false} = {}) {
  const fallback = isAislePhoto(product.fallback_image) && product.fallback_image !== product.image ?
    ` data-fallback-image="${escape(product.fallback_image)}"` : "";
  return `<img src="${escape(product.image)}" alt="${escape(alt)}"${fallback}${lazy ? ' loading="lazy"' : ""} referrerpolicy="no-referrer">`;
}

function photoCaption(product) {
  if (isAislePhoto(product.image)) return "Illustrative aisle photo";
  if (!/^https:\/\/(?:[a-z0-9-]+\.)?openfoodfacts\.org\/product\//i.test(product.photo_source_url ?? "")) return "";
  return `Photo: <a href="${escape(product.photo_source_url)}" target="_blank" rel="noopener noreferrer">Open Food Facts contributors</a> · <a href="https://creativecommons.org/licenses/by-sa/3.0/" target="_blank" rel="noopener noreferrer">CC BY-SA 3.0</a>`;
}

function shelf(items) {
  remember(items);
  return `<div class="products">${items.map(product => {
    const href = escape(productLink(product.id));
    const name = escape(product.title);
    return `<article class="product-card"><a class="product-photo" href="${href}" data-route aria-label="${name}">${productImage(product, {lazy: true})}</a>
      ${product.list_cents > product.price_cents ? '<span class="deal-tag">On sale</span>' : ""}
      <div class="product-info"><span class="brand">${escape(product.brand)}</span><a class="product-title" href="${href}" data-route>${name}</a><span class="product-unit">${escape(product.unit_label)}</span></div>
      <div class="product-bottom">${productPrice(product)}<span data-quantity="${escape(product.id)}">${quantityControl(product)}</span></div></article>`;
  }).join("")}</div>`;
}

function placementShelf(items) {
  if (!items.length) return "";
  remember(items);
  return `<section class="placements" aria-label="Featured and sponsored picks">${items.map(product => {
    const href = escape(productLink(product.id));
    const id = escape(product.id);
    const name = escape(product.title);
    const disclosure = product.disclosure === "Sponsored" ? "Sponsored" : "Featured";
    return `<article class="placement-card">
      <a class="placement-photo" data-route href="${href}" aria-label="${name}">${productImage(product)}</a>
      <div class="placement-info"><span class="placement-disclosure">${disclosure}</span><a class="product-title" data-route href="${href}">${name}</a>${productPrice(product)}</div>
      <span data-quantity="${id}">${quantityControl(product)}</span>
    </article>`;
  }).join("")}</section>`;
}

function section(title, content, url, action) {
  return `<section class="section"><div class="section-head"><h2>${escape(title)}</h2>${url ? `<a data-route class="section-link" href="${escape(url)}">${escape(action)} ${icon("arrow")}</a>` : ""}</div>${content}</section>`;
}

async function home(signal) {
  const departments = `<div class="departments">${meta.departments.slice(0, 9).map(department =>
    `<a data-route class="department-card" href="${escape(browse({department: department.name}))}"><img src="${escape(department.image)}" alt="">${escape(department.name)}</a>`).join("")}</div>`;
  main.innerHTML = `<section class="hero"><div class="hero-copy"><h1>Good food.<br>Better days.</h1><p>Summer favorites from heirloom tomatoes and fresh basil to bright citrus.</p><a class="cta" data-route href="${browse({department: "Produce"})}">Shop fresh produce ${icon("arrow")}</a></div><img src="/shop/assets/market-hero.webp" alt=""></section>
  ${section("Shop by department", departments, browse(), "Shop all")}
  <div id="home-products">${section("Market picks", state("Loading market picks…"), browse(), "See all products")}</div>`;
  try {
    const data = await api("recommend", {store, ids: Object.keys(cart()).join(",")}, signal);
    if (signal.aborted) return;
    $("#home-products").innerHTML = section("Market picks", data.items.length ? shelf(data.items.slice(0, 10)) : state("Explore our shelves", "", `<a data-route class="cta" href="${browse()}">Shop all groceries</a>`), browse(), "See all products");
  } catch {
    if (!signal.aborted) $("#home-products").innerHTML = section("Market picks", state("Market picks couldn’t load", "", retry));
  }
}

function filterOptions(key, title, multiple = false) {
  const active = params.getAll(key);
  const options = [...(currentFacets[key] ?? [])];
  active.forEach(value => {
    if (!options.some(row => row.value === value)) options.push({value, count: 0});
  });
  if (!options.length) return "";
  const all = !multiple ? `<label><input type="radio" name="${key}" data-filter="${key}" value=""${active.length ? "" : " checked"}>Any</label>` : "";
  const labels = {in_stock: "In stock", out_of_stock: "Out of stock"};
  const optionHtml = option =>
    `<label><input type="${multiple ? "checkbox" : "radio"}" name="${key}" data-filter="${key}" value="${escape(option.value)}"${active.includes(option.value) ? " checked" : ""}>${escape(labels[option.value] ?? option.value)}<small>${option.count.toLocaleString()}</small></label>`;
  const limit = ["brand", "category"].includes(key) ? 6 : options.length;
  const expanded = options.length > limit ? `<details class="facet-more" data-facet="${key}"${expandedFacets.has(key) ? " open" : ""}><summary>More ${title.toLowerCase()}</summary><div>${options.slice(limit).map(optionHtml).join("")}</div></details>` : "";
  return `<fieldset class="filter-set"><legend class="sr-only">${title}</legend><h3>${title}</h3>${all}${options.slice(0, limit).map(optionHtml).join("")}${expanded}</fieldset>`;
}

function filters() {
  const maximum = params.get("max_price");
  return `<div class="filters">
    ${filterOptions("department", "Department")}
    ${filterOptions("category", "Category")}
    ${filterOptions("brand", "Brand", true)}
    ${filterOptions("diet", "Dietary preferences", true)}
    ${filterOptions("availability", "Availability")}
    <fieldset class="filter-set"><legend class="sr-only">On sale</legend><label><input type="checkbox" data-filter="sale" value="1"${params.has("sale") ? " checked" : ""}>On sale</label></fieldset>
    <form class="filter-set" data-price-form><h3>Maximum price</h3><div class="price-limit"><label>$ <input type="number" name="maximum" min="0" max="99999" step="0.01" inputmode="decimal" aria-label="Maximum price in dollars" value="${maximum === null ? "" : Number(maximum) / 100}"></label><button class="soft-button">Apply</button></div></form>
  </div>`;
}

const facetKeys = ["department", "category", "brand", "diet", "availability", "sale", "max_price"];

function activeChips() {
  const labels = {in_stock: "In stock", out_of_stock: "Out of stock"};
  const chips = facetKeys.flatMap(key => params.getAll(key).map(value => {
    const name = key === "sale" ? "On sale" : key === "max_price" ? `Up to ${price(Number(value))}` : labels[value] ?? value;
    return `<button class="chip" data-remove="${key}" data-value="${escape(value)}" aria-label="Remove ${escape(name)} filter">${escape(name)} ${icon("close")}</button>`;
  }));
  return chips.length ? `<div class="chips">${chips.join("")}<button class="soft-button" data-clear>Clear filters</button></div>` : "";
}

function pages(data) {
  if (data.pages < 2) return "";
  const numbers = [...new Set([1, data.page - 1, data.page, data.page + 1, data.pages])]
    .filter(page => page > 0 && page <= data.pages).sort((a, b) => a - b);
  const button = (page, title, current = false) =>
    `<button class="page-button" data-page="${page}"${current ? ' aria-current="page"' : ""}>${title}</button>`;
  return `<nav class="pagination" aria-label="Results pages">
    ${data.page > 1 ? button(data.page - 1, "Previous") : ""}
    ${numbers.map((page, index) => `${index > 0 && page > numbers[index - 1] + 1 ? "<span>…</span>" : ""}${button(page, page, page === data.page)}`).join("")}
    ${data.page < data.pages ? button(data.page + 1, "Next") : ""}</nav>`;
}

function toolbar({total, search_mode, vector_limit}) {
  const options = [["relevance", "Relevance"], ["price_asc", "Price, low to high"], ["price_desc", "Price, high to low"], ["name", "Name A–Z"]];
  const sort = params.get("sort") ?? "relevance";
  const count = total.toLocaleString();
  const scope = search_mode === "vector"
    ? `${count} semantic ${total === 1 ? "match" : "matches"} · Up to ${vector_limit} per search`
    : `${count} ${total === 1 ? "product" : "products"}`;
  return `<div class="results-toolbar"><p>${scope}</p><button class="soft-button mobile-filter" data-open="filters">${icon("filter")} Filters</button><label>Sort <select id="sort">${options.map(([value, name]) => `<option value="${value}"${sort === value ? " selected" : ""}>${name}</option>`).join("")}</select></label></div>`;
}

async function results(signal) {
  const query = params.get("q");
  const department = params.get("department");
  const title = query ? `Results for “${query}”` : department || (params.has("sale") ? "Deals" : "Shop groceries");
  const heading = `<p class="breadcrumb"><a href="${path}" data-home>Home</a> / Shop</p><h1 class="page-title">${escape(title)}</h1>`;
  main.setAttribute("aria-busy", "true");
  if (!main.querySelector(".results-layout")) main.innerHTML = heading + state("Finding groceries…");
  try {
    const search = new URLSearchParams(params);
    search.delete("view");
    search.set("store", store);
    const data = await api("search", search, signal);
    if (signal.aborted) return;
    currentFacets = data.facets;
    const placements = data.placements ?? [];
    const promoted = new Set(placements.map(product => product.id));
    const organic = data.items.filter(product => !promoted.has(product.id));
    const shared = data.items.length - organic.length;
    const matchNote = shared ? `<p class="placement-caption">${shared} ${shared === 1 ? "match appears" : "matches appear"} in the picks above.</p>` : "";
    const content = data.items.length ? matchNote + (organic.length ? shelf(organic) : "") + pages(data) :
      state("No groceries found", "Try a different search or change your filters.", `<a data-route class="soft-button" href="${browse()}">Shop all groceries</a>`);
    const correction = data.corrected_query ? `<p class="correction">Showing matches for “${escape(data.corrected_query)}”</p>` : "";
    const focused = document.activeElement;
    const activeFilter = focused?.matches("[data-filter]") ? [focused.dataset.filter, focused.value, panel.contains(focused)] : null;
    main.innerHTML = `${heading}${correction}${activeChips()}<div class="results-layout">${filters()}<section class="results" aria-label="Products">${toolbar(data)}${placementShelf(placements)}${content}</section></div>`;
    if (panel.open && mode === "filters") renderPanel();
    if (activeFilter) {
      const [key, value, inPanel] = activeFilter;
      [...(inPanel ? panel : main).querySelectorAll("[data-filter]")]
        .find(input => input.dataset.filter === key && input.value === value)?.focus({preventScroll: true});
    }
    announce(`${data.total} products`);
  } catch {
    if (!signal.aborted) main.innerHTML = heading + state("Groceries couldn’t load", "Please try your search again.", retry);
  } finally {
    if (!signal.aborted) main.removeAttribute("aria-busy");
  }
}

function nutritionPanel(product) {
  if (!product.nutrition?.length && !product.serving_label) return "";
  const serving = product.serving_label ? `<p>Serving size ${escape(product.serving_label)}</p>` : "";
  const basis = product.nutrition_basis ? ` ${escape(product.nutrition_basis)}` : "";
  const measures = product.nutrition?.length ? `<table class="nutrition-table">
    <thead><tr><th scope="col">Nutrient</th><th scope="col">Amount${basis}</th></tr></thead>
    <tbody>${product.nutrition.map(({name, amount, unit}) =>
      `<tr><th scope="row">${escape(name)}</th><td>${escape(amount)} ${escape(unit)}</td></tr>`
    ).join("")}</tbody></table>` : "";
  return `<details><summary>Nutrition information</summary>${serving}${measures}</details>`;
}

function productReviews(reviews) {
  if (!reviews?.length) return "";
  const dateFormat = new Intl.DateTimeFormat("en-US", {dateStyle: "medium", timeZone: "UTC"});
  return `<section class="review-section"><h2>Reviews</h2>${reviews.map(review => {
    const score = Math.min(5, Math.max(0, Math.round(review.stars)));
    const stars = review.stars > 0 ? `<span class="review-stars" role="img" aria-label="${escape(review.stars)} out of 5 stars">${"★".repeat(score)}${"☆".repeat(5 - score)}</span>` : "";
    const label = review.synthetic ? "Sample review" : review.verified ? "Verified purchase" : "";
    const date = new Date(review.posted);
    const posted = review.posted && Number.isFinite(date.valueOf()) ? `<time datetime="${escape(review.posted)}">${dateFormat.format(date)}</time>` : "";
    return `<article class="product-review"><div class="review-meta">${stars}${label ? `<span>${label}</span>` : ""}${posted}</div>${review.text ? `<p>${escape(review.text)}</p>` : ""}</article>`;
  }).join("")}</section>`;
}

async function detail(signal) {
  main.innerHTML = '<div class="section">' + state("Loading product…") + "</div>";
  try {
    const {product, recommendations} = await api("product", {id: params.get("product"), store}, signal);
    if (signal.aborted) return;
    if (!product) throw new Error("Product unavailable");
    remember([product]);
    const department = browse({department: product.department});
    const ingredients = product.ingredients?.length ? `<details><summary>Ingredients</summary><p>${escape(product.ingredients.join(", "))}</p></details>` : "";
    const diets = product.diet?.length ? `<p class="muted">${escape(product.diet.join(" · "))}</p>` : "";
    const availability = product.available ? "In stock" : "Out of stock";
    const foodSource = /^https:\/\/fdc\.nal\.usda\.gov\//.test(product.source_url ?? "") ?
      `<a class="food-source" href="${escape(product.source_url)}" target="_blank" rel="noopener noreferrer">View USDA FoodData Central record</a>` : "";
    const image = productImage(product, {alt: isAislePhoto(product.image) ? "" : product.title});
    const caption = photoCaption(product);
    main.innerHTML = `<p class="breadcrumb"><a data-home href="${path}">Home</a> / <a href="${escape(department)}" data-route>${escape(product.department)}</a></p>
      <article class="detail"><figure class="detail-figure"><div class="detail-photo">${image}</div><figcaption${caption ? "" : " hidden"}>${caption}</figcaption></figure><div class="detail-info">
      <span class="eyebrow">${escape(product.brand)}</span><h1 class="page-title">${escape(product.title)}</h1><p class="muted">${escape(product.unit_label)} · ${availability}</p>
      <div class="product-bottom">${productPrice(product)}<span data-quantity="${escape(product.id)}" data-detail>${quantityControl(product, true)}</span></div>
      ${product.weighted ? '<p class="muted">Final price depends on weight.</p>' : ""}${product.description ? `<p>${escape(product.description)}</p>` : ""}${diets}${ingredients}${nutritionPanel(product)}${foodSource}${productReviews(product.reviews)}</div></article>
      ${recommendations.length ? section("You might also like", shelf(recommendations.slice(0, 5)), department, "Shop department") : ""}`;
  } catch {
    if (!signal.aborted) main.innerHTML = '<div class="section">' + state("Product unavailable", "Browse the market to see what’s in stock.", `<a data-route class="soft-button" href="${browse()}">Shop groceries</a>`) + "</div>";
  }
}

function draw(scroll = false) {
  if (!meta) return;
  request?.abort();
  request = new AbortController();
  const {signal} = request;
  main.removeAttribute("aria-busy");
  params = new URLSearchParams(location.search);
  searchInput.value = params.get("q") ?? "";
  if (params.has("q")) searchPreference = params.get("mode") === "vector" ? "vector" : "keyword";
  showSearchMode();
  hideSuggestions();
  renderNavigation();
  if (scroll) window.scrollTo(0, 0);
  if (params.has("product")) detail(signal);
  else if (params.has("view") || params.has("q") || params.has("department")) results(signal);
  else home(signal);
}

function announce(message) {
  $("#announcement").textContent = message;
}

function renderPanel() {
  if (mode === "basket") {
    const items = Object.values(cart());
    $("#panel-title").textContent = "Your basket";
    panelContent.innerHTML = items.length ? items.map(({product, quantity}) => {
      const current = products.get(product.id) ?? product;
      return `<div class="basket-line"><a data-route href="${escape(productLink(product.id))}">${productImage(current)}</a><div><a class="product-title" data-route href="${escape(productLink(product.id))}">${escape(product.title)}</a><p class="muted">${price(product.price_cents)} each</p></div>${quantityControl(current)}</div>`;
    }).join("") + `<div class="basket-total"><span>Estimated subtotal</span><span>${price(items.reduce((sum, line) => sum + line.quantity * line.product.price_cents, 0))}</span></div>` :
      state("Your basket is empty", "", '<button class="cta" data-close>Keep shopping</button>');
  } else if (mode === "store") {
    $("#panel-title").textContent = "Choose a store";
    panelContent.innerHTML = meta.stores.map(item => `<button class="store-option" data-store="${escape(item.id)}"${store === item.id ? ' aria-current="true"' : ""}>${icon("pin")} ${escape(item.name)}${store === item.id ? "<small>Selected</small>" : ""}</button>`).join("");
  } else if (mode === "filters") {
    $("#panel-title").textContent = "Filters";
    panelContent.innerHTML = activeChips() + filters() + '<button class="cta" data-close>See results</button>';
  }
}

function openPanel(name) {
  mode = name;
  renderPanel();
  if (!panel.open) panel.showModal();
}

async function refreshBasket() {
  basketRequest?.abort();
  basketRequest = new AbortController();
  const {signal} = basketRequest;
  const ids = Object.keys(cart()).filter(id => !products.has(id));
  if (!ids.length) return;
  const loaded = await Promise.allSettled(ids.map(id => api("product", {id, store}, signal)));
  if (signal.aborted) return;
  loaded.forEach(result => {
    if (result.status !== "fulfilled") return;
    const {product} = result.value;
    if (!product) return;
    remember([product]);
    if (cart()[product.id]) cart()[product.id].product = product;
  });
  save("basket", basket);
  if (panel.open && mode === "basket") renderPanel();
}

function changeQuantity(id, delta, source) {
  const existing = cart()[id];
  const product = products.get(id) ?? existing?.product;
  if (!product) return;
  const previous = existing?.quantity ?? 0;
  const quantity = previous + delta;
  if (quantity < 0 || (delta > 0 && quantity > product.available)) return;
  if (!basket[store]) basket[store] = {};
  if (!quantity) delete cart()[id];
  else cart()[id] = {product, quantity};
  save("basket", basket);
  renderNavigation();
  const containers = [...document.querySelectorAll("[data-quantity]")].filter(node => node.dataset.quantity === id);
  const sourceContainer = source.closest("[data-quantity]");
  containers.forEach(node => {
    node.innerHTML = quantityControl(product, node.hasAttribute("data-detail"));
  });
  if (panel.open && mode === "basket") renderPanel();
  const candidates = sourceContainer ?? (panel.open && mode === "basket" ? panelContent : null);
  if (candidates) {
    const buttons = [...candidates.querySelectorAll("[data-change]")].filter(button => button.dataset.id === id && !button.disabled);
    (buttons.find(button => Number(button.dataset.change) === delta) ?? buttons[0] ?? $(".panel-head button"))?.focus();
  }
  announce(`${product.title}, ${quantity} in basket`);
}

function hideSuggestions() {
  clearTimeout(suggestTimer);
  suggestRequest?.abort();
  suggestions.hidden = true;
  suggestions.replaceChildren();
  searchInput.setAttribute("aria-expanded", "false");
  searchInput.removeAttribute("aria-activedescendant");
  choice = -1;
}

function submitSearch(value) {
  const query = value.trim();
  hideSuggestions();
  navigate(query ? browse({q: query, ...(searchMode.value === "vector" ? {mode: "vector"} : {})}) : browse());
}

function showSearchMode() {
  searchMode.value = searchPreference;
  searchInput.placeholder = searchMode.value === "vector"
    ? "Try a meal, ingredient, or craving"
    : "Search groceries, brands, and more";
}

searchMode.addEventListener("change", () => {
  searchPreference = searchMode.value;
  showSearchMode();
  hideSuggestions();
  if (params.get("q") === searchInput.value.trim()) {
    modify(next => {
      if (searchMode.value === "vector") next.set("mode", "vector");
      else next.delete("mode");
    });
  }
});

async function getSuggestions(query) {
  suggestRequest = new AbortController();
  const {signal} = suggestRequest;
  try {
    const data = await api("suggest", {store, q: query}, signal);
    if (signal.aborted || query !== searchInput.value.trim() || !data.suggestions.length) return;
    suggestions.innerHTML = data.suggestions.map((value, index) =>
      `<li id="suggestion-${index}" role="option" data-suggestion="${escape(value)}" aria-selected="false">${icon("search")}${escape(value)}</li>`
    ).join("");
    suggestions.hidden = false;
    searchInput.setAttribute("aria-expanded", "true");
  } catch {
    // Search remains available if suggestions fail to load.
  }
}

searchInput.addEventListener("input", () => {
  hideSuggestions();
  const query = searchInput.value.trim();
  if (meta && query && searchMode.value === "keyword") suggestTimer = setTimeout(() => getSuggestions(query), 150);
});

searchInput.addEventListener("keydown", event => {
  if (event.key === "Escape") {
    hideSuggestions();
    return;
  }
  const options = [...suggestions.children];
  if (!options.length || !["ArrowDown", "ArrowUp"].includes(event.key)) return;
  event.preventDefault();
  const direction = event.key === "ArrowDown" ? 1 : -1;
  choice = choice === -1 && direction === -1 ? options.length - 1 : (choice + direction + options.length) % options.length;
  options.forEach((option, index) => option.setAttribute("aria-selected", String(index === choice)));
  searchInput.setAttribute("aria-activedescendant", options[choice].id);
});

$("#search-form").addEventListener("submit", event => {
  event.preventDefault();
  if (meta) submitSearch(suggestions.children[choice]?.dataset.suggestion ?? searchInput.value);
});

document.addEventListener("submit", event => {
  if (!event.target.matches("[data-price-form]")) return;
  event.preventDefault();
  const amount = new FormData(event.target).get("maximum");
  modify(next => {
    if (amount === "") next.delete("max_price");
    else next.set("max_price", String(Math.round(Number(amount) * 100)));
  });
});

function updateFilter(next, key, value, checked) {
  if (["brand", "diet"].includes(key)) {
    if (checked) next.append(key, value);
    else next.delete(key, value);
  } else {
    if (value && checked) next.set(key, value);
    else next.delete(key);
    if (key === "department") next.delete("category");
  }
}

document.addEventListener("error", event => {
  const image = event.target;
  if (!(image instanceof HTMLImageElement)) return;
  const caption = image.closest(".detail-figure")?.querySelector("figcaption");
  if (image.dataset.fallbackImage) {
    const fallback = image.dataset.fallbackImage;
    delete image.dataset.fallbackImage;
    image.src = fallback;
    image.alt = "";
    if (caption) {
      caption.textContent = "Illustrative aisle photo";
      caption.hidden = false;
    }
  } else {
    image.style.visibility = "hidden";
    if (caption) caption.hidden = true;
  }
}, true);

document.addEventListener("toggle", event => {
  const key = event.target.dataset?.facet;
  if (!key) return;
  if (event.target.open) expandedFacets.add(key);
  else expandedFacets.delete(key);
}, true);

document.addEventListener("change", event => {
  const target = event.target;
  if (target.id === "sort") modify(next => next.set("sort", target.value));
  if (target.matches("[data-filter]")) modify(next => updateFilter(next, target.dataset.filter, target.value, target.checked));
});

document.addEventListener("click", event => {
  const suggestion = event.target.closest("[data-suggestion]");
  if (suggestion) {
    submitSearch(suggestion.dataset.suggestion);
    return;
  }
  if (!event.target.closest("#search-form")) hideSuggestions();
  const target = event.target.closest("a, button");
  if (!target) {
    if (event.target === panel) panel.close();
    return;
  }
  const data = target.dataset;
  if (target.matches("[data-route], [data-home]") && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) {
    event.preventDefault();
    if (panel.open) panel.close();
    navigate(target.href);
    main.focus({preventScroll: true});
  } else if (target.id === "store-button" && meta) {
    openPanel("store");
  } else if (target.id === "basket-button" && meta) {
    openPanel("basket");
    refreshBasket();
  } else if ("close" in data) {
    panel.close();
  } else if (data.open) {
    openPanel(data.open);
  } else if (data.store) {
    panel.close();
    if (store === data.store) return;
    store = data.store;
    basketRequest?.abort();
    products.clear();
    save("store", store);
    const next = new URLSearchParams(location.search);
    next.delete("page");
    history.replaceState({}, "", link(next));
    draw();
    announce(`Shopping at ${currentStore().name}`);
  } else if (data.change) {
    changeQuantity(data.id, Number(data.change), target);
  } else if (data.remove) {
    modify(next => updateFilter(next, data.remove, data.value, false));
  } else if ("clear" in data) {
    modify(next => facetKeys.forEach(key => next.delete(key)));
  } else if (data.page) {
    modify(next => next.set("page", data.page), true);
  } else if ("retry" in data) {
    if (meta) draw();
    else initialize();
  }
});

window.addEventListener("popstate", () => {
  if (panel.open) panel.close();
  draw();
});

async function initialize() {
  main.innerHTML = '<div class="section">' + state("Opening the market…") + "</div>";
  try {
    meta = await api("meta");
    searchMode.hidden = !meta.search_modes?.includes("vector");
    if (meta.embedding_model) searchMode.title = meta.embedding_model.model;
    const engine = $("#shop-engine");
    engine.hidden = meta.backend !== "SloopDB";
    if (!engine.hidden) {
      engine.title = meta.engine_version ? `SloopDB ${meta.engine_version}` : "SloopDB";
    }
    if (!currentStore()) store = meta.default_store;
    draw();
  } catch {
    main.innerHTML = '<div class="section">' + state("The market couldn’t load", "Please try again.", retry) + "</div>";
  }
}

window.addEventListener("daybreak:inspect", () => { if (meta) draw(); });
initialize();
