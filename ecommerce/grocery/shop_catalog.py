"""Searchable shop catalog for the Market Street demo.

USDA identifies products and supplies the source label fields. Store stock and
base prices for these products are repeatable simulations, stored separately
from catalog facts. Weekly public offers use the demo's fixed scenario clock.
"""

import csv
import hashlib
import json
import math
import re
import sqlite3
from contextlib import closing
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from grocery import Market

PAGE_SIZE = 24
CAMPAIGN_STORES = {"014": "elm", "015": "lake"}
DEMO_TIMEZONE = ZoneInfo("America/Chicago")
# USDA Branded Foods standardizes nutrients to 100 g or 100 mL based on
# the supplied measurement unit. No conversion is performed here.
# https://fdc.nal.usda.gov/docs/Branded_Foods_Documentation_Apr2024.pdf#page=3
SERVING_UNITS = {"G": "g", "GM": "g", "GRM": "g", "ML": "mL", "MLT": "mL"}
NUTRIENTS = {
    "1008": "Energy",
    "1004": "Total fat",
    "1258": "Saturated fat",
    "1093": "Sodium",
    "1005": "Total carbohydrate",
    "1079": "Dietary fiber",
    "2000": "Total sugars",
    "1235": "Added sugars",
    "1003": "Protein",
}
DIETS = ("Gluten-free", "Vegan", "Vegetarian", "Organic")
DEPARTMENTS = (
    "Produce",
    "Bakery",
    "Dairy",
    "Pantry",
    "Frozen",
    "Snacks",
    "Beverages",
    "Meat",
    "Seafood",
    "Deli",
    "Other",
)
FEATURED = ("a01", "h01", "j02", "d02", "n01", "m02", "s02", "f01")
PILOT_CATEGORIES = {
    "tortillas": "Tortillas",
    "beans": "Canned & Bottled Beans",
    "salsa": "Dips & Salsa",
    "avocado": "Avocados",
    "cheese": "Cheese",
    "yogurt": "Yogurt",
    "cream": "Cream",
    "citrus": "Citrus",
    "herbs": "Fresh Herbs",
    "onion": "Onions",
    "tomato": "Tomatoes",
    "corn": "Frozen Vegetables",
    "peppers": "Frozen Vegetables",
    "chips": "Chips, Pretzels & Snacks",
    "pretzels": "Chips, Pretzels & Snacks",
    "rice": "Rice",
    "grains": "Other Grains & Seeds",
    "juice": "Fruit & Vegetable Juice, Nectars & Fruit Drinks",
    "water": "Water",
    "eggs": "Eggs & Egg Substitutes",
    "turkey": "Poultry, Chicken & Turkey",
    "fish": "Fish & Seafood",
    "dessert": "Ice Cream & Frozen Yogurt",
    "bread": "Breads & Buns",
}
SYNONYM_GROUPS = (
    ("soda", "pop", "soft drink", "soft drinks"),
    ("chickpea", "chickpeas", "garbanzo", "garbanzos"),
    ("cilantro", "coriander"),
    ("sparkling water", "seltzer"),
    ("ice cream", "gelato"),
    ("scallion", "green onion"),
    ("ground turkey", "turkey mince"),
    ("chili", "chilli"),
)
COMPLEMENTS = {
    "Tortillas": ("Dips & Salsa", "Canned & Bottled Beans", "Avocados", "Cheese"),
    "Dips & Salsa": ("Chips, Pretzels & Snacks", "Tortillas", "Avocados"),
    "Avocados": ("Tortillas", "Dips & Salsa", "Citrus"),
    "Canned & Bottled Beans": ("Rice", "Dips & Salsa", "Tortillas"),
    "Chips, Pretzels & Snacks": ("Dips & Salsa", "Water"),
    "Breads & Buns": ("Cheese", "Butter & Spread", "Jam, Jelly & Fruit Spreads"),
    "Fish & Seafood": ("Citrus", "Rice", "Frozen Vegetables"),
    "Yogurt": ("Cereal", "Snack, Energy & Granola Bars", "Honey"),
}
TOKEN = re.compile(r"[^\W_]+", re.UNICODE)
CLAIMS = (
    r"\bgluten[ -]free\b",
    r"\bvegan\b",
    r"\bvegetarian\b",
    r"\borganic\b",
)

# The USDA source category stays visible verbatim. These rules group its legacy
# and GS1 category names into retail departments.
DEPARTMENT_RULES = (
    ("Frozen", r"\bfrozen\b|ice cream|ice novelties"),
    (
        "Pantry",
        (
            r"sauce|dried|\bshelf stable\b.*mix|^canned (?!meat|seafood|tuna)|"
            r"^fruit[ /].*\bprepared|^vegetables?\b.*(?<!un)prepared"
        ),
    ),
    (
        "Dairy",
        r"cheese|yogurt|^milk|plant based milk|^cream|^butter|\beggs?\b|custards",
    ),
    (
        "Beverages",
        r"drink|beverage|coffee|^tea\b|^iced|\bwater\b|alcohol|^beer$|tisanes|^soda$",
    ),
    ("Seafood", r"seafood|\bfish\b|shellfish|canned tuna|^sushi$"),
    ("Meat", r"\b(meats?|poultry|turkey|sausages?|bacon|pepperoni|hotdogs)\b"),
    ("Produce", r"^pre-packaged fruit|^tomatoes$|^(fruits?|vegetables)\b.*unprepared"),
    (
        "Snacks",
        (
            r"\bsnacks?\b|candy|popcorn|^nuts/seeds|chocolate|"
            r"chewing gum|confectionery|crackers|cereal/muesli bars|^cookies|^biscuits/cookies"
        ),
    ),
    (
        "Bakery",
        (
            r"^breads?\b(?!.*mix)|bakery|^cakes\b(?!.*mix)|croissants|"
            r"^crusts|^pies/|^pastry"
        ),
    ),
    (
        "Deli",
        (
            r"deli|^prepared (subs|wraps)|sandwiches/|^cooked & prepared$|"
            r"^ready-made|^entrees, sides|^pizza$"
        ),
    ),
    (
        "Other",
        r"supplements|^health care$|^weight control$|^oral hygiene|^media$|baby/infant",
    ),
)


def department_for(category):
    return next(
        (
            name
            for name, pattern in DEPARTMENT_RULES
            if re.search(pattern, category, re.IGNORECASE)
        ),
        "Pantry" if category != "Uncategorized" else "Other",
    )


def image_for(department, family=""):
    if family:
        return f"/shop/assets/items/{family}.webp"
    slug = department.lower() if department in DEPARTMENTS[:9] else "pantry"
    return f"/shop/assets/{slug}.webp"


def json_lines(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def param(params, key, default=""):
    return (params.get(key) or [default])[0]


def bounded_int(value, default, minimum, maximum):
    try:
        return max(minimum, min(maximum, int(value)))
    except ValueError:
        return default


def selected(params, dimension):
    return list(
        dict.fromkeys(value for value in params.get(dimension, [])[:30] if value)
    )


def sql_marks(values):
    return ",".join("?" for _ in values)


def query_terms(term):
    return TOKEN.findall(term.lower()[:160])[:12]


def pretty_label(label):
    if not label.isupper():
        return label
    return re.sub(r"(['’])S\b", r"\1s", label.title())


def product_title(label):
    """Drop repeated trailing variants from the USDA display name."""
    parts = [part.strip() for part in label.split(",") if part.strip()]
    if not parts:
        return pretty_label(label)
    unique = [parts[0]]
    for part in parts[1:]:
        normalized = " ".join(TOKEN.findall(part.casefold()))
        if not normalized or not any(
            f" {normalized} "
            in " " + " ".join(TOKEN.findall(previous.casefold())) + " "
            for previous in unique
        ):
            unique.append(part)
    return pretty_label(", ".join(unique))


def intent_tokens(label):
    tokens = TOKEN.findall(label.casefold())
    # Treat common English grocery plurals as the same type. Leave short
    # tokens, mass nouns and endings such as "molasses" intact.
    return tuple(
        word[:-1]
        if len(word) > 3
        and word.endswith("s")
        and not word.endswith(("ss", "us", "oes", "ches", "shes", "sses"))
        else word[:-2]
        if word.endswith(("oes", "ches", "shes"))
        else word
        for word in tokens
    )


def intent_rank(query, title, category):
    product_type = intent_tokens(category)
    if product_type == query:
        return 0
    name = intent_tokens(title)
    if name == query:
        return 0
    if name[-len(query) :] == query and len(name) <= len(query) + 3:
        return 1
    if product_type[-len(query) :] == query:
        return 1
    return 2


def serving_details(label):
    household = label.get("household_serving_fulltext", "").strip()
    basis_unit = SERVING_UNITS.get(label.get("serving_size_unit", "").upper())
    try:
        size = float(label.get("serving_size", ""))
    except ValueError:
        size = 0
    if not basis_unit or not math.isfinite(size) or size <= 0:
        return household, ""
    metric = f"{size:g} {basis_unit}"
    display = (
        f"{household} ({metric})"
        if household and household.casefold() != metric.casefold()
        else metric
    )
    return display, f"per 100 {basis_unit}"


def public_product(row):
    product = dict(row)
    product["ingredients"] = json.loads(product["ingredients"])
    product["diet"] = [
        value for bit, value in enumerate(DIETS) if product["diet"] & (1 << bit)
    ]
    product["weighted"] = bool(product["weighted"])
    product["sale"] = product["price_cents"] < product["list_cents"]
    product["price_source"] = "pilot" if product.pop("pilot") else "simulated"
    product.pop("family")
    product.pop("priority")
    return product


class ShopCatalog:
    def __init__(
        self,
        snapshot: Path,
        release: Path | None,
        cache: Path | None,
        descriptions: Path | None = None,
        commercial: Path | None = None,
    ):
        market = Market(snapshot)
        self.stores = [{"id": row["id"], "name": row["name"]} for row in market.stores]
        self.default_store = self.stores[0]["id"]
        self.engine_search = None
        self.reviews = {}
        for review in market.reviews:
            if review["moderation"] == "published":
                self.reviews.setdefault(review["sku"], []).append(
                    {
                        key: review[key]
                        for key in ("stars", "text", "posted", "verified", "synthetic")
                    }
                )
        self._tmp = TemporaryDirectory(prefix="market-shop-") if cache is None else None
        self.path = Path(self._tmp.name) / "catalog.db" if self._tmp else Path(cache)
        if self.path.is_dir():
            self.path = self.path / "catalog.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if descriptions and descriptions.is_dir():
            descriptions = descriptions / "descriptions.jsonl"
        sources = [snapshot / "manifest.json"]
        nutrient_files = None
        if release:
            sources.extend(
                release / filename
                for filename in (
                    "supplier_labels.jsonl",
                    "retail_item_master.csv",
                )
            )
            paths = release / "nutrient.csv", release / "food_nutrient.csv"
            if all(path.is_file() for path in paths):
                nutrient_files = paths
                sources.extend(paths)
        if descriptions:
            sources.append(descriptions)
        self.circular = self.offers = self.bookings = ()
        if commercial and release:
            feeds = [
                commercial / filename
                for filename in (
                    "circular.jsonl",
                    "loyalty_offers.jsonl",
                    "media_bookings.jsonl",
                )
            ]
            sources.extend(feeds)
            self.circular, self.offers, self.bookings = (
                tuple(json_lines(path)) for path in feeds
            )
        self.circular_categories = {
            row["flight"]: row["source_category"] for row in self.circular
        }
        self.commercial_listings = {
            (CAMPAIGN_STORES[code], row["item"])
            for row in (*self.circular, *self.offers)
            for code in row["store_codes"]
            if code in CAMPAIGN_STORES
        }
        self.bookings = sorted(
            self.bookings, key=lambda row: (-(row["bid_cpc_cents"] or 0), row["flight"])
        )
        self.clock = None
        self.active_offers = {}
        signature = hashlib.sha256()
        signature.update(Path(__file__).read_bytes())
        for source in sources:
            metadata = source.stat()
            signature.update(
                str((source.resolve(), metadata.st_size, metadata.st_mtime_ns)).encode()
            )
        fingerprint = signature.hexdigest()
        with closing(self._connect()) as db:
            db.execute("CREATE TABLE IF NOT EXISTS fingerprint (value TEXT NOT NULL)")
            previous = db.execute("SELECT value FROM fingerprint").fetchone()
            if not previous or previous["value"] != fingerprint:
                self._build(
                    db, market, release, descriptions, nutrient_files, fingerprint
                )
        self.regular_prices = {
            row["sku"]: row["cents"] for row in market.offers if row["zone"] == "*"
        }
        self.sync_listings(market.listings(), market.now)

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=20)
        db.row_factory = sqlite3.Row
        return db

    def _build(self, db, market, release, descriptions, nutrient_files, fingerprint):
        db.executescript("""
            BEGIN IMMEDIATE;
            DROP TABLE IF EXISTS catalog;
            DROP TABLE IF EXISTS listing;
            DROP TABLE IF EXISTS catalog_fts;
            DROP TABLE IF EXISTS vocabulary;
            DROP TABLE IF EXISTS spelling;
            DROP TABLE IF EXISTS circular;
            DROP TABLE IF EXISTS source_label;
            DROP TABLE IF EXISTS nutrient_definition;
            DROP TABLE IF EXISTS observed_nutrient;
            CREATE TABLE source_label (
                item INTEGER PRIMARY KEY, fdc_id INTEGER NOT NULL,
                serving_label TEXT NOT NULL, nutrition_basis TEXT NOT NULL
            );
            CREATE TABLE nutrient_definition (
                id INTEGER PRIMARY KEY, name TEXT NOT NULL, unit TEXT NOT NULL,
                display_order INTEGER NOT NULL
            );
            CREATE TABLE observed_nutrient (
                fdc_id INTEGER NOT NULL, nutrient INTEGER NOT NULL, amount REAL NOT NULL,
                PRIMARY KEY (fdc_id, nutrient)
            ) WITHOUT ROWID;
            CREATE TABLE catalog (
                id TEXT UNIQUE NOT NULL, title TEXT NOT NULL, brand TEXT NOT NULL,
                department TEXT NOT NULL, category TEXT NOT NULL, image TEXT NOT NULL,
                unit_label TEXT NOT NULL, description TEXT NOT NULL, ingredients TEXT NOT NULL,
                diet INTEGER NOT NULL, weighted INTEGER NOT NULL, pilot INTEGER NOT NULL,
                family TEXT NOT NULL, priority INTEGER NOT NULL
            );
            CREATE INDEX catalog_category ON catalog(category, priority, title);
            CREATE INDEX catalog_department ON catalog(department, priority, title);
            CREATE TABLE listing (
                store TEXT NOT NULL, item INTEGER NOT NULL, price_cents INTEGER NOT NULL,
                list_cents INTEGER NOT NULL, available INTEGER NOT NULL, sale INTEGER NOT NULL,
                PRIMARY KEY(store, item)
            ) WITHOUT ROWID;
            CREATE VIRTUAL TABLE catalog_fts USING fts5(
                title, brand, department, category, ingredients, identity, keywords,
                content='', tokenize='unicode61 remove_diacritics 2', prefix='2 3 4'
            );
            CREATE VIRTUAL TABLE vocabulary USING fts5vocab(catalog_fts, 'row');
            CREATE TABLE spelling (term TEXT PRIMARY KEY, doc INTEGER NOT NULL) WITHOUT ROWID;
        """)
        with db:
            self._import_pilot(db, market)
            if release:
                self._import_release(db, release, descriptions)
                if nutrient_files:
                    self._import_nutrition(db, *nutrient_files)
            db.execute(
                "INSERT INTO spelling SELECT term, doc FROM vocabulary "
                "WHERE doc >= 2 AND length(term) BETWEEN 3 AND 30"
            )
            db.execute("DELETE FROM fingerprint")
            db.execute("INSERT INTO fingerprint VALUES (?)", (fingerprint,))

    def _import_pilot(self, db, market):
        families = {row["id"]: row for row in market.families}
        for sku in market.skus:
            f = families[sku["family"]]
            identity = sku["id"]
            family = f["id"]
            priority = FEATURED.index(family) if family in FEATURED else len(FEATURED)
            unit = (
                "per kg"
                if sku["weighted"]
                else (
                    f"{sku['quantity']} ct"
                    if sku["unit"] == "count"
                    else f"{sku['quantity']} {sku['unit']}"
                )
            )
            rowid = db.execute(
                "INSERT INTO catalog VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    identity,
                    f["title"],
                    f["brand"],
                    f["department"],
                    PILOT_CATEGORIES.get(f["role"], f["role"].title()),
                    image_for(f["department"], family),
                    unit,
                    f["description"],
                    json.dumps(sku["ingredients"]),
                    int(sku["gf_label"] == "yes"),
                    sku["weighted"],
                    1,
                    family,
                    priority + (0 if identity.endswith("-1") else 20),
                ),
            ).lastrowid
            db.execute(
                "INSERT INTO catalog_fts(rowid,title,brand,department,category,ingredients,identity,keywords) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (
                    rowid,
                    f["title"],
                    f["brand"],
                    f["department"],
                    PILOT_CATEGORIES.get(f["role"], f["role"]),
                    " ".join(sku["ingredients"]),
                    identity,
                    f["role"],
                ),
            )

    def _import_release(self, db, release, descriptions):
        with (release / "retail_item_master.csv").open(
            encoding="utf-8", newline=""
        ) as stream:
            identity = {row["source_fdc_id"]: row for row in csv.DictReader(stream)}
        editorial = (
            {str(row["fdc_id"]): row for row in json_lines(descriptions)}
            if descriptions
            else {}
        )
        for label in json_lines(release / "supplier_labels.jsonl"):
            source = label["fdc_id"]
            item = identity[source]
            sku = item["retailer_item"]
            title = product_title(item["display_name"])
            brand = pretty_label(label["brand_name"].strip())
            category = label["branded_food_category"].strip() or "Uncategorized"
            department = department_for(category)
            generated = editorial.get(source, {})
            description = (
                generated.get("description", "")
                if (
                    generated.get("retailer_item") == sku
                    and generated.get("gtin14") == item["gtin14"]
                )
                else ""
            )
            ingredients = label["ingredients"].strip()
            package = label.get("package_weight", "").strip()
            # Only explicit claims in the branded name inform dietary facets.
            # Match the beginning or a label-like separator to avoid flavored
            # descriptions or secondary ingredients implying an item-wide claim.
            diet = self._brand_claims(title)
            rowid = db.execute(
                "INSERT INTO catalog VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    sku,
                    title,
                    brand,
                    department,
                    category,
                    image_for(department),
                    package,
                    description,
                    json.dumps([ingredients] if ingredients else []),
                    diet,
                    False,
                    False,
                    sku,
                    100,
                ),
            ).lastrowid
            db.execute(
                "INSERT INTO catalog_fts(rowid,title,brand,department,category,ingredients,identity,keywords) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (
                    rowid,
                    title,
                    brand,
                    department,
                    category,
                    "",
                    f"{sku} {item['gtin14']} {label['gtin_upc']}",
                    "",
                ),
            )
            db.execute(
                "INSERT INTO source_label VALUES (?,?,?,?)",
                (rowid, int(source), *serving_details(label)),
            )
            self._simulate_listing(db, rowid, sku, department)

    @staticmethod
    def _import_nutrition(db, definitions, observations):
        with definitions.open(encoding="utf-8", newline="") as stream:
            units = {
                row["id"]: row["unit_name"].lower() for row in csv.DictReader(stream)
            }
        definitions = [
            (int(key), name, units[key], ordinal)
            for ordinal, (key, name) in enumerate(NUTRIENTS.items())
            if key in units
        ]
        db.executemany("INSERT INTO nutrient_definition VALUES (?,?,?,?)", definitions)
        wanted = {str(definition[0]) for definition in definitions}

        def facts(records):
            for row in records:
                if row["nutrient_id"] in wanted and row["amount"]:
                    amount = float(row["amount"])
                    if math.isfinite(amount) and amount >= 0:
                        yield int(row["fdc_id"]), int(row["nutrient_id"]), amount

        with observations.open(encoding="utf-8", newline="") as stream:
            db.executemany(
                "INSERT OR IGNORE INTO observed_nutrient VALUES (?,?,?)",
                facts(csv.DictReader(stream)),
            )

    @staticmethod
    def _brand_claims(title):
        return sum(
            1 << bit
            for bit, pattern in enumerate(CLAIMS)
            if re.search(r"(?:^|[,;:(]\s*)" + pattern, title, re.IGNORECASE)
        )

    def _simulate_listing(self, db, rowid, sku, department):
        digest = hashlib.blake2s(sku.encode(), digest_size=8).digest()
        base, spread = {
            "Meat": (399, 1200),
            "Seafood": (499, 1600),
            "Produce": (119, 500),
            "Pantry": (119, 650),
            "Deli": (299, 800),
            "Frozen": (229, 850),
        }.get(department, (149, 700))
        regular = (base + int.from_bytes(digest[:2], "little") % spread) // 10 * 10 + 9
        rows = []
        for offset, entry in enumerate(self.stores):
            store = entry["id"]
            stock = digest[2 + offset] % 30 if digest[5 + offset] % 10 else 0
            original = regular + offset * (digest[3] % 4) * 10
            # Simulated baseline promotions are independent of booked offers.
            discount = (
                1500
                if digest[4] % 13 == 0 and (store, sku) not in self.commercial_listings
                else 0
            )
            price = (original * (10000 - discount) + 5000) // 10000
            rows.append((store, rowid, price, original, stock, int(price < original)))
        db.executemany("INSERT INTO listing VALUES (?,?,?,?,?,?)", rows)

    @staticmethod
    def _within(clock, start, end):
        return datetime.fromisoformat(start) <= clock < datetime.fromisoformat(end)

    def _public_offers(self, clock):
        return {
            (CAMPAIGN_STORES[code], row["item"]): row
            for row in self.offers
            if row["membership"] == "public"
            and "pickup" in row["channels"]
            and row["reward"]["mechanism"] == "percent_off"
            and self._within(clock, row["starts"], row["ends"])
            for code in row["store_codes"]
            if code in CAMPAIGN_STORES
        }

    def _sync_commercial_prices(self, db, offers):
        # Recompute the small booked assortment from its regular prices so
        # expiration and demo restart also work on a reused catalog database.
        rows = []
        for store, sku in self.commercial_listings:
            offer = offers.get((store, sku))
            discount = offer["reward"]["basis_points"] if offer else 0
            rows.append((10000 - discount, int(discount > 0), store, sku))
        db.executemany(
            """
            UPDATE listing SET price_cents = (list_cents * ? + 5000) / 10000, sale = ?
            WHERE store = ? AND item = (SELECT rowid FROM catalog WHERE id = ?)
        """,
            rows,
        )

    def sync_listings(self, listings, now=None):
        """Update pilot listings and optional campaigns on the same demo timeline."""
        clock = self.clock if now is None else datetime.fromisoformat(now)
        if clock and clock.tzinfo is None:
            clock = clock.replace(tzinfo=DEMO_TIMEZONE)
        changed_clock = clock != self.clock
        offers = self._public_offers(clock) if changed_clock else self.active_offers
        with closing(self._connect()) as db, db:
            pilot = {
                row["id"]: row["rowid"]
                for row in db.execute("SELECT id,rowid FROM catalog WHERE pilot")
            }
            rows = []
            for row in listings:
                sku = row["sku"]
                price = row["cents"]
                regular = max(price, self.regular_prices.get(sku, price))
                stock = (
                    row["available"] // 1000 if row["weighted"] else row["available"]
                )
                rows.append(
                    (
                        row["store"],
                        pilot[sku],
                        price,
                        regular,
                        stock,
                        int(price < regular),
                    )
                )
            db.executemany("INSERT OR REPLACE INTO listing VALUES (?,?,?,?,?,?)", rows)
            if changed_clock:
                self._sync_commercial_prices(db, offers)
        self.clock = clock
        self.active_offers = offers

    def _store(self, params):
        store = param(params, "store", self.default_store)
        return (
            store
            if any(entry["id"] == store for entry in self.stores)
            else self.default_store
        )

    def meta(self):
        with closing(self._connect()) as db:
            departments = {
                row[0] for row in db.execute("SELECT DISTINCT department FROM catalog")
            }
        return {
            "stores": self.stores,
            "departments": [
                {"name": name, "image": image_for(name)}
                for name in DEPARTMENTS
                if name in departments
            ],
            "default_store": self.default_store,
            "featured": [family + "-1" for family in FEATURED],
            "stock_and_prices_simulated": True,
        }

    @staticmethod
    def _fts(tokens):
        if not tokens:
            return ""
        for group in SYNONYM_GROUPS:
            for alias in group:
                words = alias.split()
                for start in range(len(tokens)):
                    end = start + len(words)
                    if tokens[start:end] == words:
                        alternatives = " OR ".join(f'"{name}"' for name in group)
                        return " AND ".join(
                            [
                                *(f'"{word}"*' for word in tokens[:start]),
                                f"({alternatives})",
                                *(f'"{word}"*' for word in tokens[end:]),
                            ]
                        )
        return " AND ".join(f'"{word}"*' for word in tokens)

    @staticmethod
    def _correct(db, tokens, has_matches):
        corrections = []
        for token in tokens:
            if len(token) < 4 or not token.isalpha():
                corrections.append(token)
                continue
            matching = db.execute(
                "SELECT 1 FROM spelling WHERE term >= ? AND term < ? AND doc >= ? LIMIT 1",
                (token, token + "\U0010ffff", 4 if has_matches else 2),
            ).fetchone()
            if matching:
                corrections.append(token)
                continue
            candidates = db.execute(
                "SELECT term, doc FROM spelling WHERE term >= ? AND term < ? "
                "AND abs(length(term) - ?) <= 2 AND doc >= ?",
                (
                    token[0],
                    token[0] + "\U0010ffff",
                    len(token),
                    4 if has_matches else 2,
                ),
            )
            chosen, best = token, (0.83 if has_matches else 0.72, 0)
            for word, support in candidates:
                score = (
                    SequenceMatcher(None, token, word, autojunk=False).ratio(),
                    support,
                )
                if score > best:
                    chosen, best = word, score
            corrections.append(chosen)
        return corrections

    def _matching_query(self, db, tokens):
        query = self._fts(tokens)
        if query:
            sample = db.execute(
                "SELECT 1 FROM catalog_fts WHERE catalog_fts MATCH ? LIMIT 3", (query,)
            ).fetchall()
            if len(sample) < 3:
                corrected = self._correct(db, tokens, bool(sample))
                if corrected != tokens:
                    alternative = self._fts(corrected)
                    if db.execute(
                        "SELECT 1 FROM catalog_fts WHERE catalog_fts MATCH ? LIMIT 1",
                        (alternative,),
                    ).fetchone():
                        if sample:
                            alternative = f"({query}) OR ({alternative})"
                        return alternative, " ".join(corrected)
        return query, ""

    def _selection(self, params):
        tests, args = [], []
        for column, bit in (("department", 1), ("category", 2), ("brand", 4)):
            values = selected(params, column)
            if values:
                tests.append(
                    f"CASE WHEN c.{column} IN ({sql_marks(values)}) THEN 0 ELSE {bit} END"
                )
                args.extend(values)
        diets = selected(params, "diet")
        if diets:
            mask = sum(
                1 << index
                for index, diet in enumerate(DIETS)
                if diet.casefold() in {value.casefold() for value in diets}
            )
            tests.append("CASE WHEN c.diet & ? <> 0 THEN 0 ELSE 8 END")
            args.append(mask)
        availability = selected(params, "availability")
        if availability:
            tests.append(
                f"CASE WHEN (CASE WHEN l.available > 0 THEN 'in_stock' ELSE 'out_of_stock' END) IN ({sql_marks(availability)}) THEN 0 ELSE 16 END"
            )
            args.extend(availability)
        return " + ".join(tests) or "0", args

    @staticmethod
    def _listing_filters(params, store):
        where, args = ["l.store = ?"], [store]
        if param(params, "sale") == "1":
            where.append("l.sale = 1")
        if ceiling := param(params, "max_price"):
            where.append("l.price_cents <= ?")
            args.append(bounded_int(ceiling, 2**31 - 1, 0, 2**31 - 1))
        return where, args

    @staticmethod
    def _booking_keyword(tokens, rule):
        needle = TOKEN.findall(rule["phrase"].casefold())
        if not needle:
            return False
        if rule["match"] == "exact":
            canonical = TOKEN.findall(product_title(rule["phrase"]).casefold())
            return tokens == needle or tokens == canonical
        if rule["match"] == "phrase":
            return any(
                tokens[start : start + len(needle)] == needle
                for start in range(len(tokens) - len(needle) + 1)
            )
        return False

    def _booking_matches(self, booking, store, tokens, categories):
        product = booking["product_placement"]
        if (
            booking["state"] != "approved"
            or booking["purpose"] != "weekly_feature"
            or booking["kind"] not in ("sponsored", "retailer_feature")
            or "pickup" not in booking["fulfillment"]
            or not any(
                CAMPAIGN_STORES.get(code) == store for code in booking["store_codes"]
            )
            or not self._within(self.clock, booking["starts"], booking["ends"])
            or not self._within(
                self.clock, product["feature_from"], product["feature_until"]
            )
            or product["featured_sku"] != booking["item"]
        ):
            return False
        if deal := product["required_deal"]:
            active = self.active_offers.get((store, booking["item"]))
            if not active or active["offer"] != deal:
                return False
        if tokens:
            search = booking["search"]
            return (
                search["placement"] == "web.search.grid"
                and any(
                    self._booking_keyword(tokens, rule) for rule in search["positive"]
                )
                and not any(
                    self._booking_keyword(tokens, rule) for rule in search["negative"]
                )
            )
        browse = booking["browse"]
        return (
            browse["placement"] == "web.category.carousel"
            and browse["category"] == booking["category"]
            and self.circular_categories.get(booking["flight"]) in categories
        )

    def _placements(self, db, params, store, term):
        if (
            not self.bookings
            or not self.clock
            or param(params, "store", store) != store
            or param(params, "fulfillment", "pickup") != "pickup"
            or param(params, "channel", "pickup") != "pickup"
        ):
            return []
        tokens = TOKEN.findall(term.casefold())
        categories = selected(params, "category")
        if not tokens and not categories:
            return []
        where, listing_args = self._listing_filters(params, store)
        failure_mask, filter_args = self._selection(params)
        where.extend(("c.id = ?", "l.available > 0", f"({failure_mask}) = 0"))
        lookup = f"""
            SELECT c.*, l.price_cents, l.list_cents, l.available
            FROM catalog c JOIN listing l ON l.item = c.rowid
            WHERE {" AND ".join(where)}
        """
        results, shown = [], set()
        for booking in self.bookings:
            sku = booking["item"]
            if sku in shown or not self._booking_matches(
                booking, store, tokens, categories
            ):
                continue
            row = db.execute(lookup, [*listing_args, sku, *filter_args]).fetchone()
            if row is not None:
                item = public_product(row)
                item["disclosure"] = (
                    "Sponsored" if booking["kind"] == "sponsored" else "Featured"
                )
                results.append(item)
                shown.add(sku)
                if len(results) == 3:
                    break
        return results

    def search(self, params):
        store = self._store(params)
        term = param(params, "q").strip()[:512]
        tokens = query_terms(term)
        page = bounded_int(param(params, "page"), 1, 1, 100000)
        failure_mask, filter_args = self._selection(params)
        relevance = (
            "engine_rank, intent, in_stock DESC, rank, priority"
            if tokens
            else "priority"
        )
        order = {
            "price_asc": "price_cents, title COLLATE NOCASE, id",
            "price_desc": "price_cents DESC, title COLLATE NOCASE, id",
            "name": "title COLLATE NOCASE, id",
        }.get(
            param(params, "sort"),
            relevance + ", available DESC, title COLLATE NOCASE, id",
        )
        engine_ids = (
            self._engine_hits(store, term[:160])
            if order.startswith("engine_rank")
            else []
        )
        engine_priority = (
            (
                "CASE c.id "
                + " ".join(f"WHEN ? THEN {index}" for index in range(len(engine_ids)))
                + f" ELSE {len(engine_ids)} END"
            )
            if engine_ids
            else "0"
        )
        with closing(self._connect()) as db:
            query, correction = self._matching_query(db, tokens)
            joins = " JOIN catalog_fts ON catalog_fts.rowid = c.rowid" if query else ""
            rank = "bm25(catalog_fts, 12, 7, 1, 4, 1, 10, 2)" if query else "0"
            intent = "0"
            if query and order.startswith("engine_rank"):
                shopper_intent = intent_tokens(correction or term)
                db.create_function(
                    "intent_rank",
                    2,
                    lambda title, category: intent_rank(
                        shopper_intent, title, category
                    ),
                    deterministic=True,
                )
                intent = "intent_rank(c.title, c.category)"
            where, args = self._listing_filters(params, store)
            if query:
                where.append("catalog_fts MATCH ?")
                args.append(query)
            placements = self._placements(db, params, store, term) if page == 1 else []
            source = f"""
                FROM listing l JOIN catalog c ON c.rowid = l.item{joins}
                WHERE {" AND ".join(where)}
            """
            filters = filter_args + args
            facets, total = self._facets(db, source, failure_mask, filters, params)
            pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
            page = min(page, pages)
            rows = db.execute(
                f"""
                WITH matches AS MATERIALIZED (
                    SELECT c.rowid AS item, l.price_cents, l.list_cents, l.available, c.id, c.title,
                           c.priority, {engine_priority} AS engine_rank, {rank} AS rank,
                           {intent} AS intent, l.available > 0 AS in_stock
                    {source} AND ({failure_mask}) = 0
                ), page AS (
                    SELECT * FROM matches ORDER BY {order} LIMIT ? OFFSET ?
                )
                SELECT c.*, page.price_cents, page.list_cents, page.available
                FROM page JOIN catalog c ON c.rowid = page.item
                ORDER BY {", ".join("page." + field for field in order.split(", "))}
            """,
                engine_ids + args + filter_args + [PAGE_SIZE, (page - 1) * PAGE_SIZE],
            )
            result = {
                "items": [public_product(row) for row in rows],
                "total": total,
                "page": page,
                "pages": pages,
                "facets": facets,
                "placements": placements,
            }
            if correction:
                result["corrected_query"] = correction
            return result

    @staticmethod
    def _facets(db, source, failure_mask, filters, params):
        dimensions = (
            ("department", 1),
            ("category", 2),
            ("brand", 4),
            ("availability", 16),
        )
        summaries = [
            f"SELECT '{column}', {column}, count(*) FROM candidates "
            f"WHERE (missing & ~{bit}) = 0 AND {column} <> '' GROUP BY {column}"
            for column, bit in dimensions
        ]
        summaries.extend(
            f"SELECT 'diet', ?, count(*) FROM candidates WHERE (missing & ~8) = 0 AND diet & {1 << bit} <> 0 HAVING count(*) > 0"
            for bit in range(len(DIETS))
        )
        summaries.append(
            "SELECT 'total', '', count(*) FROM candidates WHERE missing = 0"
        )
        rows = db.execute(
            f"""
            WITH candidates AS MATERIALIZED (
                SELECT c.department, c.category, c.brand, c.diet,
                       CASE WHEN l.available > 0 THEN 'in_stock' ELSE 'out_of_stock' END AS availability,
                       {failure_mask} AS missing
                {source}
            )
            {" UNION ALL ".join(summaries)}
        """,
            filters + list(DIETS),
        )
        facets = {key: [] for key, _ in dimensions}
        facets["diet"] = []
        total = 0
        for dimension, value, count in rows:
            if dimension == "total":
                total = count
            else:
                facets[dimension].append({"value": value, "count": count})
        for dimension, values in facets.items():
            options = selected(params, dimension)
            present = {entry["value"].casefold() for entry in values}
            values.extend(
                {"value": option, "count": 0}
                for option in options
                if option.casefold() not in present
            )
            chosen = {option.casefold() for option in options}
            values.sort(
                key=lambda entry: (
                    entry["value"].casefold() not in chosen,
                    -entry["count"],
                    entry["value"].casefold(),
                )
            )
            if dimension == "brand":
                del values[50:]
        return facets, total

    def _engine_hits(self, store, term):
        if not self.engine_search or not term:
            return []
        try:
            return [
                row["sku"] for row in self.engine_search(store, term) if "sku" in row
            ][:100]
        except (OSError, RuntimeError, ValueError, KeyError):
            return []

    def suggest(self, params):
        tokens = query_terms(param(params, "q"))
        if not tokens:
            return {"suggestions": []}
        with closing(self._connect()) as db:
            query, correction = self._matching_query(db, tokens)
            rows = db.execute(
                """
                SELECT c.title FROM catalog_fts
                JOIN catalog c ON c.rowid = catalog_fts.rowid
                JOIN listing l ON l.item = c.rowid AND l.store = ?
                WHERE catalog_fts MATCH ?
                ORDER BY bm25(catalog_fts, 14, 6, 1, 4), c.priority
                LIMIT 30
            """,
                (self._store(params), query),
            )
            unique = {}
            if correction:
                unique[correction.casefold()] = correction
            for (title,) in rows:
                unique.setdefault(title.casefold(), title)
            return {"suggestions": list(unique.values())[:8]}

    @staticmethod
    def _load_product(db, store, identity):
        return db.execute(
            """
            SELECT c.*, l.price_cents, l.list_cents, l.available FROM catalog c
            JOIN listing l ON l.item = c.rowid
            WHERE l.store = ? AND c.id = ?
        """,
            (store, identity),
        ).fetchone()

    @staticmethod
    def _source_details(db, sku):
        label = db.execute(
            """
            SELECT l.* FROM source_label l JOIN catalog c ON c.rowid = l.item
            WHERE c.id = ?
        """,
            (sku,),
        ).fetchone()
        if not label:
            return {}
        details = {
            "source_url": f"https://fdc.nal.usda.gov/portal-data/external/{label['fdc_id']}",
            "nutrition": [],
        }
        if label["serving_label"]:
            details["serving_label"] = label["serving_label"]
        if label["nutrition_basis"]:
            details["nutrition"] = [
                dict(row)
                for row in db.execute(
                    """
                SELECT d.name, n.amount, d.unit FROM observed_nutrient n
                JOIN nutrient_definition d ON n.nutrient = d.id
                WHERE n.fdc_id = ?
                ORDER BY d.display_order
            """,
                    (label["fdc_id"],),
                )
            ]
            if details["nutrition"]:
                details["nutrition_basis"] = label["nutrition_basis"]
        return details

    def product(self, params):
        store = self._store(params)
        with closing(self._connect()) as db:
            row = self._load_product(db, store, param(params, "id"))
            if row is None:
                return {"product": None, "recommendations": []}
            product = public_product(row)
            product.update(self._source_details(db, row["id"]))
            product["reviews"] = self.reviews.get(row["id"], [])
            return {
                "product": product,
                "recommendations": self._recommend(db, store, [row]),
            }

    def recommend(self, params):
        store = self._store(params)
        ids = list(dict.fromkeys(param(params, "ids").split(",")))[:12]
        with closing(self._connect()) as db:
            rows = [
                row
                for identity in ids
                if identity and (row := self._load_product(db, store, identity))
            ]
            return {"items": self._recommend(db, store, rows)}

    @staticmethod
    def _recommend(db, store, rows):
        categories = list(dict.fromkeys(row["category"] for row in rows))
        complementary = list(
            dict.fromkeys(
                related
                for category in categories
                for related in COMPLEMENTS.get(category, ())
            )
        )
        excludes = {row["family"] for row in rows}
        results = []
        groups = (
            (
                complementary + categories
                if len(rows) != 1
                else categories + complementary
            ),
            list(dict.fromkeys(row["department"] for row in rows)),
        )
        for column, values in zip(("category", "department"), groups):
            # Fetch a few per aisle so the recommendations cover different
            # basket roles even when a source category contains thousands of SKUs.
            for value in dict.fromkeys(values):
                for row in db.execute(
                    f"""
                    SELECT c.*, l.price_cents, l.list_cents, l.available
                    FROM catalog c JOIN listing l ON l.item = c.rowid
                    WHERE l.store = ? AND l.available > 0 AND c.{column} = ?
                    ORDER BY c.priority, c.title LIMIT 18
                """,
                    (store, value),
                ):
                    if row["family"] in excludes:
                        continue
                    results.append(public_product(row))
                    excludes.add(row["family"])
                    if len(results) == 8:
                        return results
                    break
        if len(results) < 8:
            for row in db.execute(
                """
                SELECT c.*, l.price_cents, l.list_cents, l.available
                FROM catalog c JOIN listing l ON l.item = c.rowid
                WHERE l.store = ? AND l.available > 0 AND c.priority < 8
                ORDER BY c.priority, c.title LIMIT 36
            """,
                (store,),
            ):
                if row["family"] not in excludes:
                    results.append(public_product(row))
                    excludes.add(row["family"])
                    if len(results) == 8:
                        break
        return results
