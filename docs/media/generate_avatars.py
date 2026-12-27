"""Write the original DormBuddy illustrations for the fixed demo avatar keys."""

from pathlib import Path
from random import Random


MEDIA = Path(__file__).resolve().parents[2] / "dormbuddy" / "static" / "media"
PALETTES = [
    ("#DDE9E7", "#A9CFCA", "#246B67"),
    ("#F2DED1", "#E1AD99", "#A64835"),
    ("#DFE4F6", "#B6C5ED", "#526FBA"),
    ("#E4EACF", "#BDC891", "#566A3E"),
    ("#FFE8C5", "#F8C57C", "#935824"),
    ("#EEE2F3", "#D7BADF", "#834F8F"),
    ("#DCE7F1", "#AFCEE4", "#397A9C"),
    ("#F8E3E9", "#EAB9CC", "#9C4B6D"),
    ("#E2EEE4", "#ABCFB4", "#3B7655"),
    ("#F0E7D7", "#DFC69E", "#83594A"),
]
SKIN_TONES = [
    ("#F3CCAC", "#DEAB8B"), ("#DBA37F", "#C18664"),
    ("#CB9068", "#AE704D"), ("#B87755", "#9D5D43"),
    ("#A4674A", "#834C36"), ("#85513C", "#693C2F"),
    ("#6E4238", "#532F2B"), ("#F7D9BD", "#E8BFA2"),
]
HAIR_COLORS = ["#302725", "#4A3330", "#6F4A38", "#302839", "#272C36", "#AE6749", "#A67C49", "#573D57"]
HAIR = [
    # Paths use the same head coordinates as the skin and ears.
    ("", "M34 56Q24 29 44 24Q69 11 89 32Q97 44 91 61L84 47Q67 47 60 33Q52 48 39 48Z"),
    ("M33 87Q16 62 27 37Q37 12 68 19Q99 20 103 55L98 91Q78 101 33 87Z",
     "M29 56Q19 27 48 20Q74 10 92 30Q100 43 94 61L87 50Q72 44 64 32Q55 47 36 51Z"),
    ("M40 43Q24 28 31 16Q35 8 46 11Q57 11 57 28Z",
     "M34 59Q27 48 29 40Q35 25 62 23Q87 21 93 42L92 60L86 52Q66 48 53 35Q47 47 36 50Z"),
    ("", "M33 60Q24 55 27 47Q21 39 29 34Q25 23 38 25Q42 14 53 21Q59 13 67 19Q80 13 86 23Q98 25 97 37Q105 46 93 61L87 46Q75 49 67 39Q55 47 46 43L37 53Z"),
    ("M34 42Q28 24 61 19Q96 17 98 52L105 95Q93 100 82 96L47 100Q27 101 22 86Z",
     "M33 65Q26 54 28 41Q38 18 64 20Q91 18 98 53L92 65L86 50Q66 43 66 30Q50 47 39 53Z"),
    ("", "M34 55Q28 34 44 24Q58 16 72 22Q83 17 94 23Q96 43 84 47Q62 46 51 35Q43 49 37 53Z"),
    ("M29 55Q18 32 42 21Q61 10 82 20Q105 25 102 55L108 80Q102 94 88 93L39 94Q22 90 23 78Z",
     "M33 56Q29 36 41 26Q57 16 67 25Q82 16 94 36Q101 48 92 62L86 47Q75 42 68 30Q61 45 38 49Z"),
    ("", "M34 58Q23 40 37 27Q57 17 73 20Q92 20 95 39L90 57L84 48L85 39Q70 43 57 32Q50 43 39 46Z"),
    ("M39 89Q24 84 26 66L31 49L96 42L103 62Q105 83 92 90Z",
     "M32 57Q27 41 36 29Q52 15 73 22Q92 22 98 41L91 61L87 48Q81 47 74 40L68 45L61 40L54 44L45 40L39 49Z"),
    ("", "M34 54Q26 41 33 31Q39 23 46 25Q48 18 59 20Q65 15 72 22Q84 16 89 27Q97 30 95 44L91 56L85 48Q78 44 73 47Q65 46 63 40Q59 46 49 44Q46 48 39 47Z"),
]
HEADS = [
    "M36 50Q38 29 64 29Q88 29 92 54L90 72Q84 93 64 95Q46 94 38 73Z",
    "M37 49Q41 29 64 29Q89 29 92 52L90 76Q81 93 64 94Q45 93 38 75Z",
    "M37 50Q39 29 64 29Q89 29 91 50L90 75Q86 91 65 96Q43 91 37 74Z",
    "M36 49Q42 31 64 30Q87 29 91 52L89 75Q79 94 64 96Q48 93 38 76Z",
]
BACKDROPS = [
    '<circle cx="105" cy="27" r="13"/><circle cx="18" cy="99" r="9"/>',
    '<path d="M0 99L99 0H120L0 120ZM24 128L128 24V43L43 128Z"/>',
    '<path d="M0 81Q24 51 50 80T103 80T156 80V128H0Z"/>',
    '<circle cx="64" cy="55" r="46"/>',
    '<path d="M118 19h2v18h-2zM110 27h18v2h-18zM18 62h2v14h-2zM12 68h14v2H12z"/>',
]
GLASSES = [
    "",
    '<path d="M40 58h17q5 0 5 5t-5 5H46q-5 0-5-5Zm27 0h17l-1 5q0 5-5 5h-6q-5 0-5-5Zm-5 3q2-3 5 0" fill="none" stroke="#48323B" stroke-width="1.7"/>',
    '<g fill="none" stroke="#563C49" stroke-width="1.65"><circle cx="51" cy="62" r="9"/><circle cx="76" cy="62" r="9"/><path d="M60 61q3-3 7 0"/></g>',
]
TOPS = [
    '<path d="M49 89Q63 107 79 90" fill="none" stroke="#FFFFFF" stroke-opacity=".35" stroke-width="3"/>',
    '<path d="M48 91 63 104 79 91 75 109 64 104 53 110Z" fill="#FFFFFF" fill-opacity=".29"/>',
    '<path d="M45 93Q41 105 53 115M82 93Q86 105 75 115M53 109v16m22-16v16" fill="none" stroke="#FFFFFF" stroke-opacity=".33" stroke-width="2.5"/>',
    '<path d="M41 107H87M35 116H93M28 125H100" fill="none" stroke="#FFFFFF" stroke-opacity=".19" stroke-width="4"/>',
]

def face(seed: int) -> str:
    rng = Random(f"DormBuddy-avatar-v1-{seed:04}")
    background, ornament, shirt = PALETTES[(seed - 1) % len(PALETTES)]
    skin, shadow = rng.choice(SKIN_TONES)
    hair_color = rng.choice(HAIR_COLORS)
    back_hair, front_hair = rng.choice(HAIR)
    head = rng.choice(HEADS)
    backdrop = rng.choice(BACKDROPS)
    top = rng.choice(TOPS)
    glasses = rng.choice(GLASSES) if rng.random() < 0.54 else ""
    smile = rng.choice(["M58 78q6 5 12 0", "M59 78q5 2 10 0", "M57 77q7 8 14 0"])
    earring = '<circle cx="37" cy="71" r="1.9" fill="#FFE295"/>' if rng.random() < 0.24 else ""
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 0 128 128">
<rect width="128" height="128" fill="{background}"/>
<g fill="{ornament}">{backdrop}</g>
<path d="{back_hair}" fill="{hair_color}"/>
<path d="M17 128Q20 104 43 96L54 90H74L86 96Q109 104 112 128Z" fill="{shirt}"/>
<path d="M54 82h20l2 12q-12 11-24 0Z" fill="{shadow}"/>
{top}
<path d="M39 59q-8-4-7 6t9 8M88 58q9-4 8 7t-9 8" fill="{shadow}"/>
<path d="{head}" fill="{skin}"/>
<path d="{front_hair}" fill="{hair_color}"/>
<path d="M45 54q5-4 11-1m16 0q5-3 10 1" fill="none" stroke="{hair_color}" stroke-width="1.8" stroke-linecap="round"/>
<circle cx="51" cy="62" r="2" fill="#342837"/><circle cx="77" cy="62" r="2" fill="#342837"/>
<path d="M62 65l-2 6q3 2 7 0" fill="none" stroke="{shadow}" stroke-width="1.6" stroke-linecap="round"/>
<path d="{smile}" fill="none" stroke="#733D47" stroke-width="1.75" stroke-linecap="round"/>
{glasses}{earring}
</svg>
'''

def main() -> None:
    for seed in range(1, 1001):
        (MEDIA / f"avatar-{seed:04}.svg").write_text(face(seed), encoding="utf-8")

if __name__ == "__main__":
    main()
