"""Regions of Uzbekistan and the 'near' map. Adjacency is a starting point: verify before launch."""
REGIONS = {
    "toshkent_shahri": "Toshkent shahri", "toshkent_viloyati": "Toshkent viloyati",
    "sirdaryo": "Sirdaryo", "jizzax": "Jizzax", "samarqand": "Samarqand",
    "qashqadaryo": "Qashqadaryo", "surxondaryo": "Surxondaryo", "buxoro": "Buxoro",
    "navoiy": "Navoiy", "xorazm": "Xorazm", "qoraqalpogiston": "Qoraqalpog'iston",
    "namangan": "Namangan", "fargona": "Farg'ona", "andijon": "Andijon",
}
NEIGHBORS = {
    "toshkent_shahri": {"toshkent_viloyati"},
    "toshkent_viloyati": {"toshkent_shahri", "sirdaryo", "jizzax", "namangan"},
    "sirdaryo": {"toshkent_viloyati", "jizzax"},
    "jizzax": {"sirdaryo", "toshkent_viloyati", "samarqand", "navoiy"},
    "samarqand": {"jizzax", "navoiy", "qashqadaryo"},
    "qashqadaryo": {"surxondaryo", "samarqand", "buxoro", "navoiy"},
    "surxondaryo": {"qashqadaryo"},
    "buxoro": {"navoiy", "qashqadaryo", "xorazm", "qoraqalpogiston"},
    "navoiy": {"buxoro", "samarqand", "jizzax", "qashqadaryo", "qoraqalpogiston"},
    "xorazm": {"qoraqalpogiston", "buxoro"},
    "qoraqalpogiston": {"xorazm", "buxoro", "navoiy"},
    "namangan": {"toshkent_viloyati", "fargona", "andijon"},
    "fargona": {"namangan", "andijon"},
    "andijon": {"namangan", "fargona"},
}


def near(region: str) -> set:
    return {region} | NEIGHBORS.get(region, set())


def can_reach(viewer_region: str, listing_region: str, delivery_mode: str) -> bool:
    return listing_region in near(viewer_region) or delivery_mode == "delivers"
