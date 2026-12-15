"""Private HTML for the authorized in-memory display pair. No source or run data."""

from html import escape


STYLE = """
* {box-sizing:border-box}
html {background:#f2f5f8;color:#182838;font:100%/1.55 system-ui,sans-serif;overflow-wrap:anywhere}
main {max-width:52rem;margin:auto;padding:clamp(.75rem,4vw,2rem)}
h1,h2,h3,p {margin:0 0 .75rem}
h1 {font-size:1.5rem;letter-spacing:.12em;color:#15575b}
h2 {font-size:1.25rem;margin-top:1.75rem}
h3 {font-size:1.05rem;color:var(--accent)}
details,article {background:white;margin:.65rem 0;border:1px solid #c5d1dc;border-radius:.6rem}
summary {padding:.9rem 1rem;cursor:pointer;color:#144969;font-weight:600;border-radius:.55rem}
summary:hover {background:#e9f2f8}
summary:focus-visible {outline:3px solid #1669ab;outline-offset:2px}
details[open]>summary {border-bottom:1px solid #d7dfe6;border-radius:.55rem .55rem 0 0}
summary strong {display:block;font-size:1.15rem}
main>details[open]>summary {background:#163b50;color:white}
@media (min-height:36rem) {
    main>details[open]>summary {position:sticky;top:0;z-index:1}
    summary {scroll-margin-top:10rem}
}
section,article,details>dl {padding:clamp(.75rem,3vw,1.4rem)}
article {border-left:.32rem solid var(--accent);background:#fafcfd}
details>article {margin:0;border-radius:0 0 .5rem .5rem;border-width:0 0 0 .32rem}
.verified_conformance {--accent:#126248}
.verified_violation {--accent:#a12f2f}
.unknown {--accent:#865300}
.not_applicable {--accent:#475569}
ul {padding:0;list-style:none;display:flex;flex-wrap:wrap;gap:.55rem}
li {color:var(--accent,#475569);background:#eff3f6;font-weight:600;padding:.3rem .65rem;border-radius:.4rem}
dl {margin:0;display:grid;gap:.3rem .8rem}
dt {font-weight:600;color:#40586b}
dd {margin:0 0 .55rem}
code {font-size:.9rem}
@media (min-width:40rem) {
    dl {grid-template-columns: minmax(9rem,28%) minmax(0,1fr)}
}
"""


_STATES = {
    "verified_conformance": ("Verified conformance", "Cumplimiento verificado"),
    "verified_violation": ("Verified violation", "Incumplimiento verificado"),
    "unknown": ("Unknown", "Sin determinar"),
    "not_applicable": ("Not applicable", "No aplica"),
}

_REASON = {
    "declared_exclusion": (
        "The signed declaration excludes this dependency.",
        "La declaración firmada excluye esta dependencia."),
    "direct_source_unverified": (
        "The files needed to verify the declared import could not be confirmed.",
        "No se pudieron confirmar los archivos necesarios para verificar la importación declarada."),
    "direct_package_ambiguous": (
        "The package cannot be resolved to a unique target.",
        "No se puede determinar un destino único para el paquete."),
    "direct_site_uncertain": (
        "An import site leaves the declared dependency uncertain.",
        "Una importación impide determinar si existe la dependencia declarada."),
    "direct_dynamic": (
        "Dynamic imports prevent a conclusive static check.",
        "Las importaciones dinámicas impiden llegar a una conclusión con el análisis estático."),
    "direct_capture_incomplete": (
        "The import evidence is incomplete.",
        "La evidencia de las importaciones está incompleta."),
    "confirmed_import": (
        "The import statement and its resolved destination agree.",
        "La instrucción de importación coincide con el destino identificado."),
    "verified_static_absence": (
        "No matching static import was found in the file.",
        "No se encontró una importación estática que coincidiera en el archivo."),
    "ambiguous_form_or_literal_disagreement": (
        "The import form is ambiguous or the text and the resolved import disagree.",
        "La forma de importar es ambigua o el texto no coincide con la importación identificada."),
    "dynamic_import_uncertainty": (
        "Dynamic imports leave this dependency uncertain.",
        "Las importaciones dinámicas impiden confirmar esta dependencia."),
    "verified_literal_absence": (
        "The specified text is absent from the entire file.",
        "El texto indicado no aparece en ninguna parte del archivo."),
    "static_import_and_call_syntax": (
        "A direct call follows the corresponding import in the source.",
        "En el archivo, la llamada directa aparece después de la importación correspondiente."),
    "forbidden_source_literal": (
        "The prohibited text appears in the file. Even a comment counts.",
        "El texto prohibido aparece en el archivo. Incluso un comentario cuenta."),
    "indirect_import_uncertainty": (
        "A dynamic or wildcard import leaves the dependency uncertain.",
        "Una importación dinámica o con comodín impide confirmar la dependencia."),
    "installer_syntax_unconfirmed": (
        "The name appears, but a direct call tied to the import could not be confirmed.",
        "El nombre aparece, pero no se pudo confirmar una llamada directa vinculada a la importación."),
    "rule_or_endpoint_unverified": (
        "The policy or a file needed for this check could not be verified.",
        "No se pudo verificar la política o un archivo necesario para esta revisión."),
    "package_ambiguous": (
        "The package structure does not establish a unique destination.",
        "La estructura del paquete no permite identificar un destino único."),
    "single_file_no_layer_rule": (
        "There is no layer boundary to check in a single file.",
        "No hay un límite entre capas que revisar en un solo archivo."),
}


def _code(value):
    # Break long paths, identifiers and hashes without changing their text content.
    return "<code>" + "<wbr>".join(escape(value[i:i + 16]) for i in range(0, len(value), 16)) + "</code>"


def _fields(rows):
    return "<dl>" + "".join(f"<dt>{label}</dt><dd>{value}</dd>" for label, value in rows) + "</dl>"


def _details(title, body):
    return f"<details><summary>{title}</summary>{body}</details>"


def _guidance(item, lang):
    rule = item["rule"]
    required = rule["obligation"] == "require"
    if item["state"] == "unknown":
        why = ("The evidence cannot establish whether this rule holds.",
               "La evidencia no permite determinar si se cumple esta regla.")
        if item["reason"] == "direct_capture_incomplete":
            change = ("Reconcile the import inventory with the files in the reviewed Git tree.",
                      "Coteja el inventario de importaciones con los archivos del árbol de Git revisado.")
        elif item["reason"] == "direct_source_unverified":
            change = ("Check the source and target paths and hashes against the declared revision.",
                      "Coteja las rutas y los hashes de origen y destino con la revisión declarada.")
        elif item["reason"] == "direct_site_uncertain":
            change = ("Trace the listed imports from their exact locations to their resolved modules.",
                      "Rastrea las importaciones indicadas desde sus ubicaciones hasta los módulos de destino.")
        elif item["reason"] == "rule_or_endpoint_unverified":
            change = ("Compare the expected and observed policy hashes. Check the required files in the Git tree.",
                      "Compara los hashes esperado y observado de la política. Revisa los archivos necesarios "
                      "en el árbol de Git.")
        elif item["reason"] in ("package_ambiguous", "direct_package_ambiguous"):
            change = ("Check the package paths and resolve conflicting destinations.",
                      "Revisa las rutas del paquete y aclara cuál es el destino correcto.")
        elif item["reason"] == "installer_syntax_unconfirmed":
            change = ("Check that the module imports the installer and calls it directly before any reassignment.",
                      "Verifica que el módulo importe el instalador y lo llame directamente antes de reasignar el nombre.")
        elif item["reason"] in ("dynamic_import_uncertainty", "indirect_import_uncertainty", "direct_dynamic"):
            change = ("Trace dynamic or wildcard imports in the source file. Identify which names they introduce.",
                      "Rastrea las importaciones dinámicas o con comodín en el archivo de origen. "
                      "Identifica qué nombres introducen.")
        else:
            change = ("Compare the import statements with the policy text and trace each import to its target.",
                      "Compara las instrucciones de importación con el texto de la política y rastrea cada "
                      "importación hasta su destino.")
        check = ("Repeat the review and compare the evidence for this finding ID. "
                 "If the evidence remains inconclusive, the result stays unknown.",
                 "Repite la revisión y compara la evidencia del mismo ID de hallazgo. "
                 "Si la evidencia sigue sin ser concluyente, el resultado queda sin determinar.")
    elif "source_component" in rule:
        if required:
            why = ("The declaration requires this file to import the target module directly.",
                   "La declaración exige que este archivo importe directamente el módulo de destino.")
            change = ("Import the declared module directly from the listed source file.",
                      "Importa el módulo declarado directamente desde el archivo de origen indicado.")
            check = ("Repeat the review and confirm the import resolves to the declared target.",
                     "Repite la revisión y confirma que la importación apunte al destino declarado.")
        else:
            why = ("The declaration prohibits this direct import, even within a single component.",
                   "La declaración prohíbe esta importación directa, incluso dentro de un mismo componente.")
            change = ("Remove the direct dependency at the listed sites and use an allowed interface.",
                      "Elimina la dependencia directa en los lugares indicados y usa una interfaz permitida.")
            check = ("Repeat the review and verify static absence in the declared direction.",
                     "Repite la revisión y confirma la ausencia de importaciones estáticas en la dirección declarada.")
    elif "marker" in rule:
        if required:
            why = ("The required installer name is missing. This review also checks for a direct call.",
                   "Falta el nombre obligatorio del instalador. Esta revisión también verifica la llamada directa.")
            change = ("Import the specified installer directly and call it at module level.",
                      "Importa directamente el instalador indicado y llámalo a nivel de módulo.")
            check = ("Repeat the check and confirm both the import and the subsequent direct call.",
                     "Repite la revisión y confirma la importación y la llamada directa posterior.")
        else:
            why = ("This rule keeps web and worker startup separate in the source.",
                   "Esta regla separa en el código el inicio web del inicio del proceso de informes.")
            change = ("Remove the listed text from this file, including comments and strings.",
                      "Quita el texto indicado de este archivo, incluso en comentarios y cadenas.")
            check = ("Repeat the rule and verify absence throughout the file.",
                     "Repite la revisión y verifica que el texto no aparezca en ninguna parte del archivo.")
    elif required:
        why = ("The service rule requires this dependency to be explicit.",
               "La regla del servicio exige declarar esta dependencia de forma explícita.")
        change = ("Import the named member directly from the specified module.",
                  "Importa el elemento indicado directamente del módulo especificado.")
        check = ("Repeat the check and confirm the member and resolved target.",
                 "Repite la revisión y confirma el elemento y el destino de la importación.")
    else:
        why = ("This import couples the scan service to the command line.",
               "Esta importación vincula el servicio de análisis con la línea de comandos.")
        change = ("Remove the command-line import and use the service dependencies directly.",
                  "Quita la importación de la línea de comandos y usa las dependencias directas del servicio.")
        check = ("Repeat the rule and confirm the prohibited import is absent.",
                 "Repite la revisión y confirma que no aparezca la importación prohibida.")
    return _fields(((("Why it matters", "Por qué importa")[lang], why[lang]),
                    (("What to change", "Qué cambiar")[lang], change[lang]),
                    (("How to recheck", "Cómo volver a verificar")[lang], check[lang])))


def _import_site(site, lang):
    target = _code(site["target"]) if site["target"] is not None else ("No target", "Sin destino")[lang]
    fields = [
        _code(f"{site['line']}:{site['column']}"),
        _code(site["kind"]) + " " + _code(site["base"]) + " → " + target,
        _code(site["classification"]),
        ("Observations", "Observaciones")[lang] + " " + escape(str(site["observations"])),
    ]
    if site["kind"] == "from":
        fields.append(("Members SHA-256", "SHA-256 de los miembros")[lang] + " " + _code(site["members_sha256"]))
    return "<li>" + " · ".join(fields) + "</li>"


def _finding(item, lang, site_index):
    rule = item["rule"]
    direct = "source_component" in rule
    required = rule["obligation"] == "require"
    text = rule.get("marker") or rule.get("required_member") or rule["base"]
    if "marker" in rule:
        expectation = (("Required installer name", "Nombre obligatorio del instalador") if required
                       else ("Prohibited text", "Texto prohibido"))
        location = ("Text matches", "Coincidencias del texto")
    else:
        expectation = (("Required import", "Importación obligatoria") if required
                       else ("Prohibited import", "Importación prohibida"))
        location = ("Confirmed imports", "Importaciones confirmadas")
    target = (("Referenced file (text check only)", "Archivo de referencia (solo se revisa el texto)")
              if "marker" in rule and not required else ("Target", "Destino"))

    def lines(numbers):
        return ", ".join(escape(str(n)) for n in numbers)

    def digest(key):
        return _code(item[key]) if item[key] else ("Unverified", "Sin verificar")[lang]

    reason = item["reason"]
    state = item["state"]
    rows = [
        (expectation[lang], _code(text)),
        (("Source", "Origen")[lang], _code(rule["source"])),
        (target[lang], _code(rule["target"])),
        (("Rule", "Regla")[lang], _code(rule["rule"])),
        (("Policy and lines", "Política y líneas")[lang],
         _code(rule["policy"]) + " · " + lines(rule["policy_lines"])),
    ]
    if direct:
        exceptions = ", ".join(_code(code) for code in rule["exceptions"])
        rows.extend([
            (("Source component", "Componente de origen")[lang], _code(rule["source_component"])),
            (("Target component", "Componente de destino")[lang], _code(rule["target_component"])),
            (("Direction", "Dirección")[lang], _code(rule["direction"])),
            (("Applicability", "Aplicabilidad")[lang], _code(rule["applicability"])),
            (("Exceptions", "Excepciones")[lang], exceptions or ("None", "Ninguna")[lang]),
        ])
    for key, label in (
        ("lines", location),
        ("syntax_lines", ("Matching import syntax", "Sintaxis de importación coincidente")),
        ("literal_lines", ("Policy text matches", "Coincidencias del texto de la política")),
        ("import_lines", ("Installer imports", "Importaciones del instalador")),
        ("direct_call_lines", ("Direct call syntax", "Sintaxis de llamada directa")),
        ("corroborated_call_lines", ("Calls linked to imports", "Llamadas vinculadas a importaciones")),
        ("uncertain_lines", ("Ambiguous imports or name bindings", "Importaciones o asignaciones de nombres ambiguas")),
        ("dynamic_lines", ("Dynamic imports", "Importaciones dinámicas")),
        ("unresolved_lines", ("Unresolved imports in file", "Importaciones sin resolver en el archivo")),
    ):
        if key == "literal_lines" and "marker" in rule and item[key] == item["lines"]:
            continue  # The text matches are already the primary locations.
        if item[key]:
            rows.append((label[lang], lines(item[key])))
    if not item["lines"]:
        if state == "unknown" and not direct and item["literal_present"] is None:
            note = ("Source check unavailable.", "No se pudo revisar el código fuente.")
        elif state == "unknown":
            note = ("No corroborated match. The rule remains unresolved.",
                    "Sin coincidencia corroborada. La regla sigue sin resolverse.")
        elif state == "not_applicable":
            note = ("Outside the rule’s scope.", "Fuera del alcance de la regla.")
        else:
            note = ("Whole file checked, no match.", "Se revisó todo el archivo sin encontrar coincidencias.")
        rows.append((("Source lines", "Líneas de origen")[lang], note[lang]))

    row_label = (("Declared opportunity ID", "ID de oportunidad declarada") if direct else
                 ("Blind worksheet row ID", "ID de fila de la hoja de revisión a ciegas"))
    evidence = [
        ("ID", _code(item["id"])),
        (row_label[lang], _code(item["opportunity_id"])),
        (("State", "Estado")[lang], _code(state)),
        (("Reason", "Motivo")[lang], _code(reason)),
        (("Obligation", "Obligación")[lang], _code(rule["obligation"])),
    ]
    if item["standalone"]:
        path, pin = item["standalone"]
        evidence.append((("Only tracked file", "Único archivo registrado")[lang], _code(path)))
        evidence.append(("SHA-256", _code(pin)))
    if item["literal_present"] is not None:
        present = ("Present", "Presente") if item["literal_present"] else ("Absent", "Ausente")
        evidence.append((("Policy text", "Texto de la política")[lang], present[lang]))
    if rule["base"]:
        evidence.append((("Module", "Módulo")[lang], _code(rule["base"])))
    if item["package_sha256"] and ("marker" not in rule or required):
        evidence.append(("nico/__init__.py SHA-256", digest("package_sha256")))
    evidence.extend([
        (("Source SHA-256", "SHA-256 del origen")[lang], digest("source_sha256")),
        (("Target SHA-256", "SHA-256 del destino")[lang], digest("target_sha256")),
        (("Expected policy SHA-256", "SHA-256 esperado de la política")[lang], _code(rule["policy_sha256"])),
        (("Observed policy SHA-256", "SHA-256 observado de la política")[lang], digest("observed_policy_sha256")),
    ])
    if direct:
        evidence.append((("Evidence SHA-256", "SHA-256 de la evidencia")[lang], digest("evidence_sha256")))
        if item["sites"]:
            # Preserve the per-finding order while sharing exact witnesses for the same source.
            index = site_index.setdefault(rule["source"], {})
            refs = []
            for site in item["sites"]:
                key = tuple(sorted(site.items()))
                number, _ = index.setdefault(key, (len(index) + 1, site))
                refs.append(number)
            rows.append((("Site numbers in the source index", "Números en el índice del archivo")[lang], lines(refs)))
    details = _details(("ID and evidence", "ID y evidencia")[lang], _fields(evidence))
    guidance = _guidance(item, lang) if item["action"] else ""
    return (f'<article class="{escape(state)}"><h3>{_STATES[state][lang]}</h3><p>{_REASON[reason][lang]}</p>'
            f"{_fields(rows)}{guidance}{details}</article>")


def _edition(evidence, lang):
    data = evidence["record"]
    findings = data["findings"]
    policy = data["direct_policy"]
    site_index = {}
    overview = "".join(
        f'''<li class="{state}">{label[lang]} · {sum(item["state"] == state for item in findings)}</li>'''
        for state, label in _STATES.items()
    )
    scope = (
        "Static checks cover NICO scan service imports, web and worker startup and any declared "
        "direct Python imports listed here. Other dependencies, "
        "canonical pipeline continuity and runtime isolation are outside this review. "
        "Unresolved imports listed for each file remain unknown outside the specific rule.",
        "La revisión estática abarca las importaciones del servicio de análisis de NICO, el inicio web "
        "y del proceso de informes y las importaciones directas de Python declaradas aquí. "
        "Quedan fuera las demás dependencias, la continuidad del flujo canónico "
        "y el aislamiento en tiempo de ejecución. Las importaciones sin resolver de cada archivo "
        "siguen sin determinarse fuera de la regla específica.",
    )
    excluded = ("Unsupported entries excluded", "Entradas no admitidas y excluidas")[lang]
    provenance = (
        "Internal predictions excluded from independent validation. No independent labels are shown.",
        "Predicciones internas excluidas de la validación independiente. No se muestran etiquetas independientes.",
    )
    revision = _fields([
        (("Repository", "Repositorio")[lang], _code(data["repository"])),
        (("Commit", "Confirmación de Git")[lang], _code(data["commit_sha"])),
        (("Tree", "Árbol de Git")[lang], _code(data["tree_sha"])),
        (("Case", "Caso")[lang], _code(evidence["case_sha256"])),
        (("Run binding SHA-256", "SHA-256 del vínculo con la ejecución")[lang], _code(data["run_binding_sha256"])),
        (("Receipt", "Comprobante")[lang], _code(data["receipt_sha256"])),
        (("Inventory", "Inventario")[lang], _code(data["inventory_sha256"])),
        (("Observation", "Observación")[lang], _code(data["observation_sha256"])),
    ])
    revision += f"<p>{provenance[lang]}</p>" + _fields([
        (("Record version", "Versión del registro")[lang], _code(data["version"])),
        (("Record SHA-256", "SHA-256 del registro")[lang], _code(data["digest"])),
        (("Frozen blind worksheet inventory SHA-256",
          "SHA-256 del inventario congelado de la hoja de revisión a ciegas")[lang],
         _code(data["study_inventory_sha256"])),
        (("Input SHA-256", "SHA-256 de la entrada")[lang], _code(data["input_sha256"])),
        (("Evaluator SHA-256", "SHA-256 del evaluador")[lang], _code(data["evaluator_sha256"])),
        (("Rule set SHA-256", "SHA-256 del conjunto de reglas")[lang], _code(data["population_sha256"])),
    ])
    declaration = [
        (("Declaration status", "Estado de la declaración")[lang], _code(policy["status"])),
        (("Version", "Versión")[lang], _code(policy["version"])),
        (("Evaluator SHA-256", "SHA-256 del evaluador")[lang], _code(policy["evaluator_sha256"])),
        (("Rule set SHA-256", "SHA-256 del conjunto de reglas")[lang], _code(policy["population_sha256"])),
        (("Binding SHA-256", "SHA-256 del vínculo")[lang], _code(policy["binding_sha256"])),
    ]
    if policy["status"] == "missing_declaration":
        message = ("Missing independent signed declaration. No additional direct Python import rules were evaluated.",
                   "Falta la declaración independiente firmada. No se evaluaron reglas adicionales de "
                   "importaciones directas de Python.")[lang]
        policy_notice = f'<article class="unknown"><h3>{message}</h3></article>'
    elif policy["status"] == "authenticated":
        message = ("Authenticated direct Python import policy", "Política autenticada de importaciones directas de Python")
        policy_notice = f"<p><strong>{message[lang]}</strong> · {_code(policy['policy'])}</p>"
        if not any("source_component" in item["rule"] and item["rule"]["applicability"] == "applies"
                   for item in findings):
            abstention = ("No declared rule applies. This review abstains from a direct Python conformance decision.",
                          "Ninguna regla declarada aplica. La revisión se abstiene de emitir un dictamen "
                          "sobre las importaciones directas de Python.")[lang]
            policy_notice += f'<article class="not_applicable"><h3>{abstention}</h3></article>'
        declaration.extend([
            (("Policy", "Política")[lang], _code(policy["policy"])),
            (("Policy SHA-256", "SHA-256 de la política")[lang], _code(policy["policy_sha256"])),
            (("Import sites SHA-256", "SHA-256 de las ubicaciones de importación")[lang], _code(policy["sites_sha256"])),
        ])
    else:
        raise ValueError("preview_display_unavailable")
    revision += ("<h3>Direct Python imports</h3>", "<h3>Importaciones directas de Python</h3>")[lang]
    revision += _fields(declaration)
    notice = ("Unscored · No independent validation", "Sin puntuación · Sin validación independiente")[lang]
    parts = [f"<section><p><strong>{notice}</strong></p>{policy_notice}<p>{scope[lang]}</p>",
             f"<ul>{overview}<li>{excluded} · {escape(str(data['unsupported']))}</li></ul>",
             _details(("Revision and evidence", "Revisión y evidencia")[lang], revision)]
    selected = [item for item in findings if item["action"]]
    if len(selected) > 3 or any(item["state"] not in ("verified_violation", "unknown") for item in selected):
        raise ValueError("preview_display_unavailable")
    parts.append(("<h2>Next steps</h2>", "<h2>Próximos pasos</h2>")[lang])
    if not selected:
        parts.append(("<p>No actions identified within this scope.</p>",
                      "<p>No se identificaron acciones dentro de este alcance.</p>")[lang])
    for state in ("verified_violation", "unknown"):
        parts.extend(_finding(item, lang, site_index) for item in selected if item["state"] == state)

    if len(selected) < len(findings):
        parts.append(("<h2>Other checks</h2>", "<h2>Otras revisiones</h2>")[lang])
    for item in findings:
        if not item["action"]:
            rule = item["rule"]
            name = rule.get("marker") or rule.get("required_member") or rule["base"]
            title = f"{_STATES[item['state']][lang]} · {_code(rule['source'])} · {_code(name)}"
            parts.append(_details(title, _finding(item, lang, site_index)))

    if site_index:
        parts.append(("<h2>Import site index by source</h2>", "<h2>Índice de importaciones por archivo</h2>")[lang])
        parts.append(("<p>Each entry starts with line and UTF-8 byte column, both numbered from 1.</p>",
                      "<p>Cada entrada comienza con la línea y la columna en bytes UTF-8. Ambas empiezan en 1.</p>")[lang])
        for source, index in site_index.items():
            entries = "".join(_import_site(site, lang) for _, site in index.values())
            parts.append(_details(_code(source), f"<ol>{entries}</ol>"))

    parts.append(("<h2>Separate prerequisites</h2>", "<h2>Requisitos previos por separado</h2>")[lang])
    parts.append(("<p>File bytes match the reviewed versions. This check does not establish behavior.</p>",
                  "<p>Solo se confirmó que los bytes coinciden con las versiones revisadas. "
                  "Esto no demuestra cómo funciona el sistema.</p>")[lang])
    for item in data["prerequisites"]:
        locations = "<br>".join(_code(path) for path in item["locations"])
        parts.append(_details(_code(item["predicate"]), _fields([
            (("Locations", "Ubicaciones")[lang], locations),
            ("SHA-256", _code(item["member_sha256"])),
        ])))
    return "".join(parts) + "</section>"


def render(pair) -> str:
    """Render only the shared projection supplied by the private review callback."""
    data = pair["en-US"]["evidence"]
    if data is not pair["es-MX"]["evidence"]:
        raise ValueError("preview_display_unavailable")
    return (
        '<!doctype html><html lang="en-US"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<title>NICO · Architecture Conformance · Automated internal review • Unscored · '
        'Revisión interna automatizada • Sin puntuación</title>'
        f'<style>{STYLE}</style></head>'
        '<body><main><h1>NICO</h1><p>Choose a language · <span lang="es-MX">Elige un idioma</span></p>'
        '<details lang="en-US" name="edition"><summary>English (US) · Architecture Conformance '
        '<strong>Automated internal review • Unscored</strong></summary>'
        + _edition(data, 0) + '</details>'
        '<details lang="es-MX" name="edition"><summary>Español (México) · Conformidad de la arquitectura '
        '<strong>Revisión interna automatizada • Sin puntuación</strong></summary>'
        + _edition(data, 1) + '</details></main></body></html>'
    )
