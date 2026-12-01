-- Commercial initiative, shopper incentive, and media placement are separate records.
CREATE TABLE initiative (
    id TEXT PRIMARY KEY NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('weekly_ad','seasonal','supplier_launch','clearance','always_on')),
    owner_team TEXT NOT NULL, external_brief TEXT, starts INTEGER NOT NULL, ends INTEGER NOT NULL CHECK(ends>starts)
);
CREATE TABLE initiative_deal (
    initiative_id TEXT NOT NULL REFERENCES initiative, promo_id TEXT NOT NULL REFERENCES promotion, PRIMARY KEY(initiative_id,promo_id)
);
CREATE TABLE flight (
    id TEXT PRIMARY KEY NOT NULL, initiative_id TEXT NOT NULL REFERENCES initiative, name TEXT NOT NULL,
    payer TEXT REFERENCES vendor, kind TEXT NOT NULL CHECK(kind IN ('sponsored','retailer_feature')),
    state TEXT NOT NULL CHECK(state IN ('draft','approved','paused','cancelled')), starts INTEGER NOT NULL, ends INTEGER NOT NULL CHECK(ends>starts),
    priority INTEGER NOT NULL, budget_cents INTEGER CHECK(budget_cents>=0), cpc_bid_cents INTEGER CHECK(cpc_bid_cents>=0),
    CHECK(kind!='sponsored' OR (payer IS NOT NULL AND budget_cents IS NOT NULL AND cpc_bid_cents IS NOT NULL))
);
CREATE TABLE creative (
    id TEXT PRIMARY KEY NOT NULL, headline TEXT NOT NULL, artwork_uri TEXT, destination TEXT NOT NULL,
    locale TEXT NOT NULL, disclosure TEXT, approval TEXT NOT NULL CHECK(approval IN ('draft','approved','withdrawn'))
);
CREATE TABLE featured_item (
    flight_id TEXT NOT NULL REFERENCES flight, sku_id TEXT NOT NULL REFERENCES sku, creative_id TEXT NOT NULL REFERENCES creative,
    starts INTEGER NOT NULL, ends INTEGER NOT NULL CHECK(ends>starts), priority INTEGER NOT NULL,
    required_promo_id TEXT REFERENCES promotion, PRIMARY KEY(flight_id,sku_id,starts)
);
CREATE TABLE placement (
    id TEXT PRIMARY KEY NOT NULL, surface TEXT NOT NULL CHECK(surface IN ('search','category','home','pdp','cart','circular','buy_again')),
    format TEXT NOT NULL CHECK(format IN ('grid','carousel','banner','shelf')), channel TEXT NOT NULL CHECK(channel IN ('web','app','in_store','print')),
    max_items INTEGER NOT NULL CHECK(max_items>0)
);
CREATE TABLE flight_placement (
    flight_id TEXT NOT NULL REFERENCES flight, placement_id TEXT NOT NULL REFERENCES placement,
    PRIMARY KEY(flight_id,placement_id)
);
CREATE TABLE flight_market (
    flight_id TEXT NOT NULL REFERENCES flight, node_id TEXT NOT NULL REFERENCES node,
    mode TEXT NOT NULL CHECK(mode IN ('pickup','delivery','in_store')), PRIMARY KEY(flight_id,node_id,mode)
);
CREATE TABLE keyword_trigger (
    flight_id TEXT NOT NULL REFERENCES flight, term TEXT NOT NULL, match TEXT NOT NULL CHECK(match IN ('exact','phrase')),
    polarity TEXT NOT NULL CHECK(polarity IN ('include','exclude')), PRIMARY KEY(flight_id,term,match,polarity)
);
CREATE TABLE category_trigger (
    flight_id TEXT NOT NULL REFERENCES flight, category_id TEXT NOT NULL REFERENCES category, include_descendants INTEGER NOT NULL CHECK(include_descendants IN (0,1)),
    polarity TEXT NOT NULL CHECK(polarity IN ('include','exclude')), PRIMARY KEY(flight_id,category_id,polarity)
);
CREATE TABLE media_event (
    id TEXT PRIMARY KEY NOT NULL, flight_id TEXT NOT NULL REFERENCES flight, sku_id TEXT NOT NULL REFERENCES sku,
    placement_id TEXT NOT NULL REFERENCES placement, request_id TEXT NOT NULL, position INTEGER NOT NULL CHECK(position>0),
    occurred_at INTEGER NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('impression','click')), parent_impression TEXT REFERENCES media_event,
    charge_cents INTEGER NOT NULL CHECK(charge_cents>=0), CHECK(kind!='impression' OR (parent_impression IS NULL AND charge_cents=0)),
    CHECK(kind!='click' OR parent_impression IS NOT NULL)
);
CREATE TABLE redemption (
    id TEXT PRIMARY KEY NOT NULL, promo_id TEXT NOT NULL REFERENCES promotion, sale_line TEXT NOT NULL REFERENCES receipt_line,
    shopper_id TEXT REFERENCES shopper, uses INTEGER NOT NULL CHECK(uses>0), savings_cents INTEGER NOT NULL CHECK(savings_cents>0),
    UNIQUE(promo_id,sale_line)
);
-- Explicit buy and reward pools for mixed-product and BOGO offers.
-- Category-based source offers are expanded as of the offer revision into eligible SKUs.
CREATE TABLE offer_pool (
    promo_id TEXT NOT NULL REFERENCES promotion, pool_no INTEGER NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('buy','reward')), required_q INTEGER NOT NULL CHECK(required_q>0),
    unit TEXT NOT NULL CHECK(unit IN ('each','g','ml','cents')), PRIMARY KEY(promo_id,pool_no)
);
CREATE TABLE offer_pool_item (
    promo_id TEXT NOT NULL, pool_no INTEGER NOT NULL, sku_id TEXT NOT NULL REFERENCES sku,
    PRIMARY KEY(promo_id,pool_no,sku_id), FOREIGN KEY(promo_id,pool_no) REFERENCES offer_pool
);
CREATE TABLE funding_agreement (
    id TEXT PRIMARY KEY NOT NULL, vendor_id TEXT REFERENCES vendor, initiative_id TEXT NOT NULL REFERENCES initiative,
    ref TEXT NOT NULL, basis TEXT NOT NULL CHECK(basis IN ('fixed_fee','per_redemption','share_of_savings','per_click')),
    rate INTEGER NOT NULL CHECK(rate>=0), cap_cents INTEGER CHECK(cap_cents>=0)
);
CREATE TABLE media_attribution (
    media_event_id TEXT NOT NULL REFERENCES media_event, receipt_line_id TEXT NOT NULL REFERENCES receipt_line,
    policy_version TEXT NOT NULL, credited_cents INTEGER NOT NULL CHECK(credited_cents>=0),
    PRIMARY KEY(media_event_id,receipt_line_id,policy_version)
);
