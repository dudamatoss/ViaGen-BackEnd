"""Tipos do Google compartilhados pela pesquisa (`pesquisa.py`) e pela identificação (`identificacao.py`).

Antes cada módulo tinha a sua lista de hospedagem; as duas divergiam (rv_park, mobile_home_park...). Esta é a fonte
única da hospedagem e dos tipos de atração natural/turística aceitos fora do município (M4).
"""

HOSPEDAGEM: frozenset[str] = frozenset(
    {
        "lodging", "hotel", "hostel", "motel", "inn", "resort_hotel", "guest_house", "bed_and_breakfast",
        "cottage", "campground", "farmstay", "extended_stay_hotel", "camping_cabin", "private_guest_room",
        "japanese_inn", "budget_japanese_inn", "mobile_home_park", "rv_park",
    }
)

# Bar e balada (I1): a IA os marca como `restaurante` (M1), então a identificação os aceita nessa categoria.
BAR: frozenset[str] = frozenset(
    {
        "bar", "pub", "wine_bar", "cocktail_bar", "irish_pub", "sports_bar", "lounge_bar", "hookah_bar",
        "beer_garden", "brewery", "brewpub", "gastropub", "bar_and_grill",
    }
)
BALADA: frozenset[str] = frozenset(
    {"night_club", "dance_hall", "karaoke", "live_music_venue", "comedy_club", "event_venue"}
)

# Natureza e ecoturismo: o único tipo de lugar aceito a até 60 km do centro, fora do município (M4/M7).
NATURAIS: frozenset[str] = frozenset(
    {
        "natural_feature", "park", "national_park", "state_park", "nature_preserve", "hiking_area", "garden",
        "botanical_garden", "wildlife_park", "wildlife_refuge", "beach", "ski_resort",
    }
)
# Tipos de atração URBANA: igreja, museu, monumento... ficam presos à cidade pedida (M7), mesmo com `tourist_attraction`.
URBANOS: frozenset[str] = frozenset(
    {
        "church", "place_of_worship", "hindu_temple", "mosque", "synagogue", "museum", "art_museum", "history_museum",
        "art_gallery", "city_hall", "library", "stadium", "performing_arts_theater", "opera_house", "monument",
        "sculpture", "plaza", "fountain", "castle", "bridge", "cultural_landmark", "historical_landmark",
        "historical_place", "cultural_center", "amusement_park", "water_park", "aquarium", "zoo", "market",
        "tourist_information_center", "visitor_center", "observation_deck", "marina",
    }
)
# `tourist_attraction` sozinho (a Gruta do Lago Azul só vem com ele) vale como natureza se o NOME for de natureza.
PALAVRAS_DE_NATUREZA: frozenset[str] = frozenset(
    {
        "gruta", "caverna", "abismo", "buraco", "cachoeira", "cachoeiras", "cascata", "rio", "lagoa", "lago", "serra",
        "canion", "trilha", "cratera", "ilha", "mirante", "nascente", "balneario", "recanto", "ecologico", "ecoturismo",
        "estancia", "cavern", "cave", "falls", "waterfall", "river", "lake", "canyon", "praia", "flutuacao", "cenote",
    }
)
# Bairro: aceito como lugar quando a parada é passeio/atração e o nome confere de forma estrita (M8).
BAIRRO: frozenset[str] = frozenset({"neighborhood", "sublocality", "sublocality_level_1", "sublocality_level_2"})
