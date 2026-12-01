-- Buying, receiving, fresh production and store sales.
CREATE TABLE vendor (
    id TEXT PRIMARY KEY NOT NULL, legal_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('grower','manufacturer','distributor','broker','service'))
);
CREATE TABLE vendor_item (
    id TEXT PRIMARY KEY NOT NULL, vendor_id TEXT NOT NULL REFERENCES vendor, vendor_code TEXT NOT NULL,
    sku_id TEXT NOT NULL REFERENCES sku, order_pack TEXT NOT NULL, case_gtin TEXT,
    stock_q_per_pack INTEGER NOT NULL CHECK(stock_q_per_pack>0), lead_days INTEGER NOT NULL CHECK(lead_days>=0),
    source_id TEXT NOT NULL REFERENCES source_record, UNIQUE(vendor_id,vendor_code)
);
CREATE TABLE buy_cost (
    item_id TEXT NOT NULL REFERENCES vendor_item, starts INTEGER NOT NULL, ends INTEGER, cents_per_pack INTEGER NOT NULL CHECK(cents_per_pack>=0),
    currency TEXT NOT NULL CHECK(currency='USD'), PRIMARY KEY(item_id,starts), CHECK(ends IS NULL OR starts<ends)
);
CREATE TABLE purchase_order (
    id TEXT PRIMARY KEY NOT NULL, vendor_id TEXT NOT NULL REFERENCES vendor, destination TEXT NOT NULL REFERENCES node,
    ordered_at INTEGER NOT NULL, expected_at INTEGER NOT NULL
);
CREATE TABLE po_line (
    po_id TEXT NOT NULL REFERENCES purchase_order, line_no INTEGER NOT NULL,
    item_id TEXT NOT NULL REFERENCES vendor_item, packs INTEGER NOT NULL CHECK(packs>0),
    agreed_cents_per_pack INTEGER NOT NULL CHECK(agreed_cents_per_pack>=0), PRIMARY KEY(po_id,line_no)
);
CREATE TABLE inbound_receipt (
    id TEXT PRIMARY KEY NOT NULL, po_id TEXT NOT NULL, line_no INTEGER NOT NULL,
    lot_id TEXT NOT NULL REFERENCES lot, received_at INTEGER NOT NULL, received_q INTEGER NOT NULL CHECK(received_q>0),
    rejected_q INTEGER NOT NULL CHECK(rejected_q BETWEEN 0 AND received_q),
    FOREIGN KEY(po_id,line_no) REFERENCES po_line
);
CREATE TABLE production_batch (
    id TEXT PRIMARY KEY NOT NULL, node_id TEXT NOT NULL REFERENCES node, output_lot TEXT NOT NULL REFERENCES lot,
    finished_at INTEGER NOT NULL, produced_q INTEGER NOT NULL CHECK(produced_q>0)
);
CREATE TABLE batch_input (
    batch_id TEXT NOT NULL REFERENCES production_batch, lot_id TEXT NOT NULL REFERENCES lot,
    consumed_q INTEGER NOT NULL CHECK(consumed_q>0), PRIMARY KEY(batch_id,lot_id)
);
CREATE TABLE stock_movement (
    id TEXT PRIMARY KEY NOT NULL, node_id TEXT NOT NULL REFERENCES node, lot_id TEXT NOT NULL REFERENCES lot,
    occurred_at INTEGER NOT NULL, delta_q INTEGER NOT NULL CHECK(delta_q<>0),
    reason TEXT NOT NULL CHECK(reason IN ('opening','receipt','transfer','sale','spoilage','donation','count','return','production')),
    source_id TEXT NOT NULL REFERENCES source_record
);
CREATE TABLE pos_ticket (
    id TEXT PRIMARY KEY NOT NULL, node_id TEXT NOT NULL REFERENCES node, till TEXT NOT NULL, local_number TEXT NOT NULL,
    business_date TEXT NOT NULL, closed_at INTEGER NOT NULL, shopper_id TEXT REFERENCES shopper,
    web_order_id TEXT UNIQUE REFERENCES sale_order, UNIQUE(node_id,till,business_date,local_number)
);
CREATE TABLE pos_line (
    ticket_id TEXT NOT NULL REFERENCES pos_ticket, line_no INTEGER NOT NULL, sku_id TEXT NOT NULL REFERENCES sku,
    scanned_code TEXT, stock_q INTEGER NOT NULL, net_goods_cents INTEGER NOT NULL,
    tax_cents INTEGER NOT NULL, PRIMARY KEY(ticket_id,line_no)
);
