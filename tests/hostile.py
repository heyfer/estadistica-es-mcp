"""Entradas hostiles reutilizables para parsers de texto no confiable (D-18, untrusted-input.md punto 2).

Cada caso es (id, bytes). Cada test de parser parametriza sobre estas listas y exige su error tipado
y 0 peticiones de red.
"""

# valores de tipo errado para cualquier campo (el campo correcto nunca es ninguno de estos)
WRONG_TYPES = [("None", None), ("int", 1), ("bool", True), ("lista", []), ("str vacia", "")]

# válidos en JSON y en YAML: cuerpo vacío o de tipo errado en la raíz, anidado profundo, bytes no UTF-8
COMMON = [
    ("vacio", b""),
    ("objeto vacio", b"{}"),
    ("cero", b"0"),
    ("lista vacia", b"[]"),
    ("null", b"null"),
    ("true", b"true"),
    ("str vacia", b'""'),
    ("anidado profundo", b"[" * 3000 + b"]" * 3000),
    ("no utf8", b"\xff\xfe\x00{"),
]

# solo JSON: constantes no finitas (json.loads las acepta por defecto)
JSON_ONLY = [
    ("anidado profundo json", b"[" * 100_000),  # json aguanta 3000 niveles; hace falta más para RecursionError
    ("NaN", b"[NaN]"),
    ("Infinity", b"[Infinity]"),
    ("-Infinity", b"[-Infinity]"),
]

_BOMB = b"- &a [x, x]\n" + b"".join(
    b"- &%s [%s]\n" % (n, b", ".join([b"*" + p] * 9)) for n, p in zip((bytes([c]) for c in b"bcdef"), (bytes([c]) for c in b"abcde"))
)

# solo YAML
YAML_ONLY = [
    ("alias bomba", _BOMB),
    ("python/object", b"- !!python/object/apply:os.system [echo hostil]\n"),
    ("yes", b"- id: G-01\n  confirmado: yes\n"),
    ("Yes", b"- id: G-01\n  confirmado: Yes\n"),
]


def oversized(limit: int, valid: bytes = b"") -> bytes:
    """`valid` (un documento bueno) + relleno hasta limit+1 bytes; se construye al pedirlo, no se guarda.
    Con `valid` solo el límite de tamaño puede rechazarlo."""
    return valid + b" " * (limit + 1 - len(valid))
