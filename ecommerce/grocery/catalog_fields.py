"""Shared catalog taxonomy and source label formatting."""

import json
import math
import re
from zoneinfo import ZoneInfo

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
