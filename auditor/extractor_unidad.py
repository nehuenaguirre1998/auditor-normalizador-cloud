import re
import unicodedata
from typing import Dict, List, Optional, Tuple

UNIDADES_PRESENTACION: Dict[str, str] = {
    "g": "g", "gr": "g", "grs": "g", "grm": "g", "grms": "g", "gramo": "g", "gramos": "g",
    "kg": "kg", "kgs": "kg", "kilo": "kg", "kilos": "kg", "kilogramo": "kg", "kilogramos": "kg", "kl": "kg", "kls": "kg",
    "mg": "mg", "mgs": "mg", "miligramo": "mg", "miligramos": "mg",
    "mcg": "mcg", "ug": "mcg", "ui": "ui",
    "oz": "oz", "onza": "oz", "onzas": "oz",
    "lb": "lb", "lbs": "lb", "libra": "lb", "libras": "lb",
    "ml": "ml", "mls": "ml", "mililitro": "ml", "mililitros": "ml",
    "cc": "cc", "cm3": "cc", "cm³": "cc",
    "l": "l", "lt": "l", "lts": "l", "ltr": "l", "ltrs": "l", "litro": "l", "litros": "l",
    "gal": "gal", "galon": "gal", "galones": "gal",
    "un": "un", "u": "un", "ud": "un", "uds": "un", "uni": "un", "unid": "un", "unidad": "un", "unidades": "un",
    "pza": "pza", "pzas": "pza", "pieza": "pza", "piezas": "pza",
    "par": "par", "pares": "par",
    "sobre": "sobres", "sobres": "sobres",
    "saquito": "saquitos", "saquitos": "saquitos",
    "capsula": "capsulas", "capsulas": "capsulas", "cápsula": "capsulas", "cápsulas": "capsulas",
    "comprimido": "comprimidos", "comprimidos": "comprimidos", "comp": "comprimidos",
    "tableta": "tabletas", "tabletas": "tabletas",
    "gragea": "grageas", "grageas": "grageas",
    "ampolla": "ampollas", "ampollas": "ampollas",
    "rollo": "rollos", "rollos": "rollos",
    "pano": "panos", "panos": "panos", "paño": "panos", "paños": "panos",
    "hoja": "hojas", "hojas": "hojas",
    "dosis": "dosis",
    "lavado": "lavados", "lavados": "lavados",
    "m": "m", "mt": "m", "mts": "m", "metro": "m", "metros": "m",
    "cm": "cm", "cms": "cm", "centimetro": "cm", "centimetros": "cm", "centímetro": "cm", "centímetros": "cm",
    "mm": "mm", "mms": "mm", "milimetro": "mm", "milimetros": "mm", "milímetro": "mm", "milímetros": "mm",
    "pulg": "pulg", "pulgada": "pulg", "pulgadas": "pulg",
}

UNIDADES_FISICAS = {
    "g", "kg", "mg", "mcg", "ui", "oz", "lb", "ml", "cc", "l", "gal", "m", "cm", "mm", "pulg"
}

_UNIT_PATTERN = "|".join(re.escape(u) for u in sorted(UNIDADES_PRESENTACION.keys(), key=len, reverse=True))
PRESENTACION_REGEX = re.compile(
    rf"(?i)(?:(?<![a-zA-Z0-9áéíóúñ])|\d\s*[x×]\s*)(?:[x×]\s*)?(\d+(?:[.,]\d+)?)\s*({_UNIT_PATTERN})\.?(?=$|[\s\-\)\]/,;:+])"
)


def slug_texto(texto: str) -> str:
    s = unicodedata.normalize("NFD", (texto or "").strip().lower())
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", s)


def singular_basico(texto: str) -> str:
    s = slug_texto(texto)
    if len(s) > 4 and s.endswith("es") and not s.endswith("ces"):
        return s[:-2]
    if len(s) > 3 and s.endswith("s"):
        return s[:-1]
    return s


def extraer_presentacion_unidad(nombre: str) -> Tuple[str, str]:
    if not nombre:
        return "", ""
    texto = re.sub(r"(?i)\bc\.c\.?", "cc", str(nombre))
    matches: List[Tuple[str, str]] = []
    for m in PRESENTACION_REGEX.finditer(texto):
        num_str = m.group(1).replace(",", ".").strip()
        try:
            val = float(num_str)
            if val <= 0:
                continue
            num_clean = str(int(val)) if val.is_integer() else f"{val:g}"
        except ValueError:
            continue
        unit_clean = UNIDADES_PRESENTACION.get(m.group(2).lower().rstrip("."))
        if num_clean and unit_clean:
            matches.append((num_clean, unit_clean))

    if not matches:
        return "", ""
    fisicas = [p for p in matches if p[1] in UNIDADES_FISICAS]
    return fisicas[-1] if fisicas else matches[-1]


def validar_ean_gs1(codigo: str) -> Optional[str]:
    digitos = re.sub(r"\D", "", str(codigo or ""))
    if len(digitos) not in (8, 12, 13, 14) or len(set(digitos)) == 1:
        return None
    if len(digitos) == 13 and digitos[:2] in {str(i) for i in range(20, 30)}:
        return None
    if len(digitos) in (8, 12) and digitos.startswith("2"):
        return None
    cuerpo = digitos[:-1]
    verificador = int(digitos[-1])
    suma = sum(int(ch) * (3 if idx % 2 == 0 else 1) for idx, ch in enumerate(reversed(cuerpo)))
    return digitos if ((10 - (suma % 10)) % 10) == verificador else None