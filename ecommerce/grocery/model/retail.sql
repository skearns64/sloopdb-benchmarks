CREATE TABLE node (
    id TEXT PRIMARY KEY NOT NULL, banner TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('store','dc','dark_store')),
    name TEXT NOT NULL, zone TEXT NOT NULL, tz TEXT NOT NULL, latitude REAL NOT NULL, longitude REAL NOT NULL,
    CHECK(latitude BETWEEN -90 AND 90 AND longitude BETWEEN -180 AND 180)
);
CREATE TABLE service_area (
    node_id TEXT NOT NULL REFERENCES node, postal_code TEXT NOT NULL, mode TEXT NOT NULL CHECK(mode IN ('delivery','pickup')),
    PRIMARY KEY(node_id,postal_code,mode)
);
CREATE TABLE assortment (
    node_id TEXT NOT NULL REFERENCES node, sku_id TEXT NOT NULL REFERENCES sku, mode TEXT NOT NULL,
    starts INTEGER NOT NULL, ends INTEGER, aisle TEXT, min_life_s INTEGER NOT NULL DEFAULT 0 CHECK(min_life_s>=0),
    CHECK(mode IN ('in_store','pickup','delivery')), CHECK(ends IS NULL OR starts<ends),
    PRIMARY KEY(node_id,sku_id,mode,starts)
);
CREATE TABLE lot (
    id TEXT PRIMARY KEY NOT NULL, sku_id TEXT NOT NULL REFERENCES sku, label_id TEXT,
    supplier_lot TEXT NOT NULL, sell_until INTEGER, recalled INTEGER NOT NULL DEFAULT 0 CHECK(recalled IN (0,1)),
    FOREIGN KEY(label_id,sku_id) REFERENCES label_revision(id,sku_id), UNIQUE(id,sku_id)
);
CREATE TABLE stock (
    node_id TEXT NOT NULL REFERENCES node, lot_id TEXT NOT NULL REFERENCES lot,
    on_hand_q INTEGER NOT NULL CHECK(on_hand_q>=0), blocked_q INTEGER NOT NULL CHECK(blocked_q BETWEEN 0 AND on_hand_q),
    PRIMARY KEY(node_id,lot_id)
);
CREATE TABLE stock_policy (
    node_id TEXT NOT NULL REFERENCES node, sku_id TEXT NOT NULL REFERENCES sku,
    safety_q INTEGER NOT NULL CHECK(safety_q>=0), PRIMARY KEY(node_id,sku_id)
);
CREATE TABLE price (
    id TEXT PRIMARY KEY NOT NULL, sku_id TEXT NOT NULL REFERENCES sku, scope TEXT NOT NULL CHECK(scope IN ('chain','zone','node')),
    scope_key TEXT NOT NULL, mode TEXT NOT NULL CHECK(mode IN ('in_store','pickup','delivery')),
    currency TEXT NOT NULL CHECK(currency='USD'), cents INTEGER NOT NULL CHECK(cents>=0),
    per_stock_q INTEGER NOT NULL CHECK(per_stock_q>0), starts INTEGER NOT NULL, ends INTEGER,
    CHECK(ends IS NULL OR starts<ends), CHECK(scope!='chain' OR scope_key='*'),
    UNIQUE(sku_id,scope,scope_key,mode,starts)
);
CREATE TABLE promotion (
    id TEXT PRIMARY KEY NOT NULL, name TEXT NOT NULL, starts INTEGER NOT NULL, ends INTEGER NOT NULL CHECK(ends>starts),
    audience TEXT NOT NULL CHECK(audience IN ('public','member','clipped')),
    mechanism TEXT NOT NULL CHECK(mechanism IN ('amount_off','percent_off','bundle_price','buy_get')),
    threshold_q INTEGER NOT NULL CHECK(threshold_q>0), benefit INTEGER NOT NULL CHECK(benefit>=0),
    stack_group TEXT NOT NULL, limit_per_order INTEGER NOT NULL CHECK(limit_per_order>0),
    CHECK(mechanism!='percent_off' OR benefit<=10000)
);
CREATE TABLE promotion_item (
    promo_id TEXT NOT NULL REFERENCES promotion, sku_id TEXT NOT NULL REFERENCES sku,
    PRIMARY KEY(promo_id,sku_id)
);
CREATE TABLE promotion_market (
    promo_id TEXT NOT NULL REFERENCES promotion, node_id TEXT NOT NULL REFERENCES node,
    mode TEXT NOT NULL CHECK(mode IN ('in_store','pickup','delivery')), PRIMARY KEY(promo_id,node_id,mode)
);
CREATE TABLE shopper (
    id TEXT PRIMARY KEY NOT NULL, loyalty_member INTEGER NOT NULL CHECK(loyalty_member IN (0,1))
);
CREATE TABLE clipped_coupon (
    shopper_id TEXT NOT NULL REFERENCES shopper, promo_id TEXT NOT NULL REFERENCES promotion,
    clipped_at INTEGER NOT NULL, PRIMARY KEY(shopper_id,promo_id)
);
CREATE TABLE slot (
    id TEXT PRIMARY KEY NOT NULL, node_id TEXT NOT NULL REFERENCES node, mode TEXT NOT NULL CHECK(mode IN ('pickup','delivery')),
    cutoff INTEGER NOT NULL, starts INTEGER NOT NULL, ends INTEGER NOT NULL, capacity INTEGER NOT NULL CHECK(capacity>=0),
    CHECK(cutoff<=starts AND starts<ends), UNIQUE(id,node_id,mode)
);
CREATE TABLE basket (
    id TEXT PRIMARY KEY NOT NULL, shopper_id TEXT REFERENCES shopper, node_id TEXT NOT NULL REFERENCES node,
    mode TEXT NOT NULL CHECK(mode IN ('pickup','delivery')), postal_code TEXT, slot_id TEXT,
    created_at INTEGER NOT NULL, budget_cents INTEGER CHECK(budget_cents>=0),
    UNIQUE(id,node_id), UNIQUE(id,slot_id),
    FOREIGN KEY(slot_id,node_id,mode) REFERENCES slot(id,node_id,mode)
);
CREATE TABLE basket_line (
    basket_id TEXT NOT NULL REFERENCES basket, line_no INTEGER NOT NULL, sku_id TEXT NOT NULL REFERENCES sku,
    requested_q INTEGER NOT NULL CHECK(requested_q>0), substitution TEXT NOT NULL CHECK(substitution IN ('none','approved_only','best_match')),
    max_line_cents INTEGER CHECK(max_line_cents>=0), PRIMARY KEY(basket_id,line_no)
);
CREATE TABLE line_constraint (
    basket_id TEXT NOT NULL, line_no INTEGER NOT NULL, kind TEXT NOT NULL, code TEXT NOT NULL, required_status TEXT NOT NULL,
    PRIMARY KEY(basket_id,line_no,kind,code), FOREIGN KEY(basket_id,line_no) REFERENCES basket_line
);
CREATE TABLE approved_replacement (
    basket_id TEXT NOT NULL, line_no INTEGER NOT NULL, sku_id TEXT NOT NULL REFERENCES sku,
    PRIMARY KEY(basket_id,line_no,sku_id), FOREIGN KEY(basket_id,line_no) REFERENCES basket_line
);
CREATE TABLE stock_hold (
    id TEXT PRIMARY KEY NOT NULL, basket_id TEXT NOT NULL, line_no INTEGER NOT NULL, node_id TEXT NOT NULL, lot_id TEXT NOT NULL,
    qty INTEGER NOT NULL CHECK(qty>0), starts INTEGER NOT NULL, ends INTEGER NOT NULL CHECK(ends>starts),
    FOREIGN KEY(basket_id,line_no) REFERENCES basket_line, FOREIGN KEY(basket_id,node_id) REFERENCES basket(id,node_id),
    FOREIGN KEY(node_id,lot_id) REFERENCES stock
);
CREATE TABLE slot_hold (
    id TEXT PRIMARY KEY NOT NULL, slot_id TEXT NOT NULL REFERENCES slot, basket_id TEXT NOT NULL REFERENCES basket,
    starts INTEGER NOT NULL, ends INTEGER NOT NULL CHECK(ends>starts),
    FOREIGN KEY(basket_id,slot_id) REFERENCES basket(id,slot_id)
);
CREATE TABLE sale_order (
    id TEXT PRIMARY KEY NOT NULL, basket_id TEXT NOT NULL UNIQUE REFERENCES basket, placed_at INTEGER NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('placed','picking','ready','completed','cancelled'))
);
CREATE TABLE order_line (
    order_id TEXT NOT NULL REFERENCES sale_order, line_no INTEGER NOT NULL, requested_sku TEXT NOT NULL REFERENCES sku,
    requested_order_q INTEGER NOT NULL CHECK(requested_order_q>0), quoted_stock_q INTEGER NOT NULL CHECK(quoted_stock_q>0),
    quoted_cents INTEGER NOT NULL CHECK(quoted_cents>=0), PRIMARY KEY(order_id,line_no)
);
CREATE TABLE pick (
    id TEXT PRIMARY KEY NOT NULL, order_id TEXT NOT NULL, line_no INTEGER NOT NULL, node_id TEXT NOT NULL, lot_id TEXT NOT NULL,
    picked_stock_q INTEGER NOT NULL CHECK(picked_stock_q>0), picked_at INTEGER NOT NULL,
    disposition TEXT NOT NULL CHECK(disposition IN ('accepted','rejected')),
    UNIQUE(id,order_id), FOREIGN KEY(order_id,line_no) REFERENCES order_line, FOREIGN KEY(node_id,lot_id) REFERENCES stock
);
CREATE TABLE receipt_line (
    id TEXT PRIMARY KEY NOT NULL, order_id TEXT NOT NULL REFERENCES sale_order, pick_id TEXT REFERENCES pick,
    kind TEXT NOT NULL CHECK(kind IN ('goods','discount','deposit','tax','fee','refund')),
    cents INTEGER NOT NULL, price_id TEXT REFERENCES price, promo_id TEXT REFERENCES promotion,
    CHECK(kind!='goods' OR (pick_id IS NOT NULL AND price_id IS NOT NULL)),
    CHECK(kind NOT IN ('discount','refund') OR cents<=0),
    FOREIGN KEY(pick_id,order_id) REFERENCES pick(id,order_id)
);
CREATE TABLE review (
    id TEXT PRIMARY KEY NOT NULL, sku_id TEXT NOT NULL REFERENCES sku, shopper_id TEXT REFERENCES shopper,
    pick_id TEXT REFERENCES pick, stars INTEGER NOT NULL CHECK(stars BETWEEN 1 AND 5), body TEXT,
    moderation TEXT NOT NULL CHECK(moderation IN ('pending','published','hidden')), created_at INTEGER NOT NULL
);
CREATE TABLE change_event (
    source TEXT NOT NULL, event_id TEXT NOT NULL, entity_type TEXT NOT NULL, entity_key TEXT NOT NULL,
    seq INTEGER NOT NULL CHECK(seq>=0), effective_at INTEGER NOT NULL, arrived_at INTEGER NOT NULL,
    after_json TEXT NOT NULL CHECK(json_valid(after_json)),
    PRIMARY KEY(source,event_id), UNIQUE(source,entity_type,entity_key,seq)
);
