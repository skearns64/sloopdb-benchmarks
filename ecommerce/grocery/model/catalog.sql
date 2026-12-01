-- Reference schema for the relational generator. UTC instants are Unix seconds.
-- Quantity columns ending in _q use the explicitly named unit or the SKU stock unit.
PRAGMA foreign_keys = ON;

CREATE TABLE source_record (
    id TEXT PRIMARY KEY NOT NULL, source TEXT NOT NULL, release TEXT NOT NULL,
    external_key TEXT NOT NULL, recorded_at INTEGER NOT NULL, content_sha256 TEXT NOT NULL,
    UNIQUE(source, release, external_key)
);
CREATE TABLE brand (
    id TEXT PRIMARY KEY NOT NULL, name TEXT NOT NULL, owner TEXT, private_label INTEGER NOT NULL CHECK(private_label IN (0,1))
);
CREATE TABLE category (
    id TEXT PRIMARY KEY NOT NULL, parent_id TEXT REFERENCES category, name TEXT NOT NULL
);
CREATE TABLE family (
    id TEXT PRIMARY KEY NOT NULL, brand_id TEXT NOT NULL REFERENCES brand, title TEXT NOT NULL
);
CREATE TABLE family_category (
    family_id TEXT NOT NULL REFERENCES family, category_id TEXT NOT NULL REFERENCES category,
    PRIMARY KEY(family_id, category_id)
);
CREATE TABLE sku (
    id TEXT PRIMARY KEY NOT NULL, family_id TEXT NOT NULL REFERENCES family, variant_name TEXT NOT NULL,
    stock_unit TEXT NOT NULL CHECK(stock_unit IN ('each','g','ml')),
    order_unit TEXT NOT NULL CHECK(order_unit IN ('each','g','ml')),
    order_increment INTEGER NOT NULL CHECK(order_increment > 0),
    stock_q_per_order_unit_est REAL NOT NULL CHECK(stock_q_per_order_unit_est > 0),
    net_q INTEGER CHECK(net_q > 0), net_unit TEXT CHECK(net_unit IN ('each','g','ml')),
    handling TEXT NOT NULL CHECK(handling IN ('ambient','chilled','frozen','hot')),
    CHECK((net_unit IS NULL) = (net_q IS NULL))
);
CREATE TABLE identifier (
    scheme TEXT NOT NULL, issuer TEXT NOT NULL, code TEXT NOT NULL, sku_id TEXT NOT NULL REFERENCES sku,
    starts INTEGER NOT NULL, ends INTEGER, CHECK(ends IS NULL OR starts < ends),
    PRIMARY KEY(scheme,issuer,code,starts)
);
CREATE TABLE label_revision (
    id TEXT PRIMARY KEY NOT NULL, sku_id TEXT NOT NULL REFERENCES sku,
    source_id TEXT NOT NULL REFERENCES source_record, ingredients_verbatim TEXT,
    serving_text TEXT, serving_quantity REAL CHECK(serving_quantity > 0), serving_unit TEXT,
    published_at INTEGER NOT NULL, UNIQUE(id,sku_id), CHECK((serving_quantity IS NULL) = (serving_unit IS NULL))
);
CREATE TABLE label_fact (
    label_id TEXT NOT NULL REFERENCES label_revision, kind TEXT NOT NULL CHECK(kind IN ('allergen','diet','certification')),
    code TEXT NOT NULL, status TEXT NOT NULL, evidence TEXT NOT NULL,
    CHECK((kind='allergen' AND status IN ('contains','may_contain','declared_free','unknown'))
       OR (kind IN ('diet','certification') AND status IN ('affirmed','negated','unknown'))),
    PRIMARY KEY(label_id,kind,code)
);
CREATE TABLE nutrient (
    label_id TEXT NOT NULL REFERENCES label_revision, code TEXT NOT NULL,
    amount REAL NOT NULL CHECK(amount >= 0), unit TEXT NOT NULL,
    basis TEXT NOT NULL CHECK(basis IN ('serving','100g','100ml')),
    PRIMARY KEY(label_id,code,basis)
);
CREATE TABLE asset (
    id TEXT PRIMARY KEY NOT NULL, sku_id TEXT NOT NULL REFERENCES sku, label_id TEXT,
    role TEXT NOT NULL CHECK(role IN ('front','back','nutrition','ingredients','lifestyle')),
    uri TEXT NOT NULL, alt_text TEXT NOT NULL, rights_source TEXT NOT NULL, position INTEGER NOT NULL,
    FOREIGN KEY(label_id,sku_id) REFERENCES label_revision(id,sku_id)
);
CREATE TABLE recipe (
    id TEXT PRIMARY KEY NOT NULL, title TEXT NOT NULL, servings INTEGER NOT NULL CHECK(servings>0)
);
CREATE TABLE recipe_line (
    recipe_id TEXT NOT NULL REFERENCES recipe, line_no INTEGER NOT NULL, ingredient_role TEXT NOT NULL,
    needed_q INTEGER NOT NULL CHECK(needed_q>0), unit TEXT NOT NULL CHECK(unit IN ('each','g','ml')),
    PRIMARY KEY(recipe_id,line_no)
);
CREATE TABLE sku_yield (
    sku_id TEXT NOT NULL REFERENCES sku, ingredient_role TEXT NOT NULL,
    yield_q INTEGER NOT NULL CHECK(yield_q>0), yield_unit TEXT NOT NULL CHECK(yield_unit IN ('each','g','ml')),
    per_stock_q INTEGER NOT NULL CHECK(per_stock_q>0), PRIMARY KEY(sku_id,ingredient_role)
);
CREATE TABLE substitute (
    requested_sku TEXT NOT NULL REFERENCES sku, candidate_sku TEXT NOT NULL REFERENCES sku,
    reason TEXT NOT NULL, priority INTEGER NOT NULL, CHECK(requested_sku<>candidate_sku),
    PRIMARY KEY(requested_sku,candidate_sku)
);
