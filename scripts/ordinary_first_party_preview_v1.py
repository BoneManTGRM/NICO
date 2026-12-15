"""Local HTML projection of a fresh, unsigned record. No evidence ingestion."""
from html import escape

from nico.ordinary_first_party_policy_v1 import VERSION as PROPOSED_POLICY
from scripts import ordinary_conformance_display_v1 as display
from scripts import ordinary_conformance_screen_v1 as screen


_TITLE = ("Automated Architecture Conformance • First-party • Unscored",
          "Conformidad automatizada de la arquitectura • Primera parte • Sin puntuación")
_STATE = {"pass": "verified_conformance", "violation": "verified_violation",
          "unknown": "unknown", "not_applicable": "not_applicable"}

_STYLE = screen.STYLE + """
main {max-width:58rem}
main>input {margin:0 .4rem 0 1rem;accent-color:#15575b}
label {cursor:pointer}
input:checked+label {font-weight:700;color:#15575b}
#en:checked~[lang=es-MX],#es:checked~[lang=en-US] {display:none}
section {padding-inline:0}
section>ul {display:grid;grid-template-columns:repeat(auto-fit,minmax(10rem,1fr))}
article h3 {display:flex;justify-content:space-between;gap:.5rem;flex-wrap:wrap}
article h3 code {color:#182838}
.scope {color:#40586b}
@media print {input,label {display:none} article {break-inside:avoid}}
"""


def _lines(numbers):
    return ", ".join(str(number) for number in numbers)


def _rule(row, data, lang):
    rule, outcome = row["rule"], row["outcome"]
    reason = row["reason"]
    state = _STATE[outcome]
    required = rule["obligation"] == "require"
    expectation = ("Required import", "Importación obligatoria") if required else (
        "Prohibited import", "Importación prohibida")
    explanation = (("Outside the declared scope.", "Fuera del alcance declarado.")
                   if outcome == "not_applicable" else screen._REASON[reason])
    fields = [
        (expectation[lang], screen._code(rule["base"])),
        (("Source", "Origen")[lang], screen._code(rule["source"])),
        (("Target", "Destino")[lang], screen._code(rule["target"])),
        (("Draft line", "Línea del borrador")[lang], _lines(rule["policy_lines"])),
        (("Rule origin", "Origen de la regla")[lang],
         screen._code(data["witness"] + ":" + _lines(row["witness_lines"]))),
    ]
    for key, labels in (("lines", ("Confirmed lines", "Líneas confirmadas")),
                        ("uncertain_lines", ("Ambiguous imports", "Importaciones ambiguas")),
                        ("dynamic_lines", ("Dynamic imports", "Importaciones dinámicas"))):
        if row[key]:
            fields.append((labels[lang], _lines(row[key])))
    if reason == "verified_static_absence":
        fields.append((("Search scope", "Alcance de la búsqueda")[lang],
                       ("Entire source file", "Todo el archivo de origen")[lang]))
    if outcome in ("unknown", "violation"):
        guidance = screen._guidance(dict(rule=rule, state=state, reason=reason), lang)
    elif outcome == "pass":
        check = (("Recheck the listed lines against the exact target.",
                  "Verifica las líneas indicadas contra el destino exacto.") if required else
                 ("Recheck every import in this file for the prohibited dependency.",
                  "Verifica que ninguna importación de este archivo use la dependencia prohibida."))
        guidance = screen._fields([(("How to verify", "Cómo verificar")[lang], check[lang])])
    else:
        guidance = ""
    reference = screen._details(("Evidence references", "Referencias de evidencia")[lang], screen._fields([
        (("Outcome", "Resultado")[lang], screen._code(outcome)),
        (("Reason", "Motivo")[lang], screen._code(reason)),
        (("Import sites SHA-256", "SHA-256 de las importaciones")[lang], screen._code(row["sites_sha256"])),
    ]))
    return (f'<article class="{state}" data-rule="{escape(rule["rule"])}" data-outcome="{outcome}">'
            f'<h3>{screen._code(rule["rule"])} <span>{screen._STATES[state][lang]}</span></h3>'
            f'<p>{explanation[lang]}</p>{screen._fields(fields)}{guidance}{reference}</article>')


def _edition(data, digest, locale, lang):
    counts = "".join(f'<li class="{state}" data-count="{key}">{screen._STATES[state][lang]} '
                     f'<b>{data["counts"][key]}</b></li>' for key, state in _STATE.items())
    verified, applicable = data["verified"], data["applicable"]
    summary = ((f"{verified} of {applicable} applicable rules verified",
                f"{verified} de {applicable} reglas aplicables verificadas") if applicable else
               ("Unavailable • No applicable rules", "No disponible • No hay reglas aplicables"))
    scope = ("Unsigned draft • Offline only. Direct Python module imports in the declared direction. "
             "This check establishes neither runtime isolation nor overall design quality.",
             "Borrador sin firma • Solo sin conexión. Se revisan las importaciones directas de módulos de Python "
             "en la dirección declarada. Esta revisión no acredita el aislamiento en ejecución ni la calidad general del diseño.")
    pins = [("Repository", "Repositorio", "repository"), ("Commit", "Commit", "commit_sha"),
            ("Tree", "Árbol", "tree_sha"), ("Inventory SHA-256", "SHA-256 del inventario", "inventory_sha256"),
            ("Draft SHA-256", "SHA-256 del borrador", "policy_sha256"), ("Analyzer", "Analizador", "analyzer"),
            ("Matcher SHA-256", "SHA-256 del comparador", "matcher_sha256")]
    fields = [(("Proposed policy (inactive)", "Política propuesta (inactiva)")[lang],
               screen._code(PROPOSED_POLICY))]
    fields.extend(((en, es)[lang], screen._code(data[k])) for en, es, k in pins)
    scan = data["scan"]
    if scan["complete"]:
        fields.append((("All import sites SHA-256", "SHA-256 de todas las importaciones")[lang],
                       screen._code(scan["sites_sha256"])))
        note = (f'Full source file parsed. {scan["alias_count"]} imported names.',
                f'Se analizó todo el archivo de origen y se detectaron {scan["alias_count"]} nombres importados.')[lang]
        if scan["unresolved_lines"]:
            note += (" Import origins unresolved on lines ", " Origen de importaciones sin resolver en las líneas ")[lang]
            note += _lines(scan["unresolved_lines"]) + "."
            note += (" A possible match to a declared target prevents a pass.",
                     " Una posible coincidencia con un destino declarado impide confirmar el cumplimiento.")[lang]
    else:
        note = ("Incomplete source scan.", "Análisis del archivo incompleto.")[lang]
    fields.extend((screen._code(path), screen._code(member["sha256"])) for path, member in data["members"].items())
    details = screen._details(("Exact source and file hashes", "Código fuente exacto y hashes de archivos")[lang],
                              screen._fields(fields))
    rules = "".join(_rule(row, data, lang) for row in data["rules"])
    return (f'<section lang="{locale}" data-evidence="{digest}" data-applicable="{applicable}">'
            f'<h2>{_TITLE[lang]}</h2><p class="scope">{scope[lang]}</p>'
            f'<strong>{summary[lang]}</strong><ul>{counts}</ul>'
            f'<p>{screen._code(data["repository"])} · {screen._code(data["commit_sha"][:12])}</p><p>{note}</p>'
            f'{rules}<p>SHA-256 · {screen._code(digest)}</p>{details}</section>')


def render(record, digest):
    if record["mode"] != "offline_unsigned" or display._digest(record) != digest:
        raise ValueError("unsigned_projection_mismatch")
    shared = display._immutable(record)
    return ('<!doctype html><html lang="en-US"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">'
            f'<title>NICO · {_TITLE[0]}</title><style>{_STYLE}</style></head><body><main>'
            '<h1>NICO</h1><input type="radio" id="en" name="edition" checked><label for="en">English</label>'
            '<input type="radio" id="es" name="edition"><label for="es" lang="es-MX">Español (México)</label>'
            + _edition(shared, digest, "en-US", 0) + _edition(shared, digest, "es-MX", 1)
            + '</main></body></html>')
