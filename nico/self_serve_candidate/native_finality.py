"""Lifecycle labels for the authorized automated C/C++ edition only."""

# The review companion and integrity sheet accompany the assessment. A human
# decision remains open even after the separate private delivery is authorized.
# Match only whole labels on the corresponding renderer's own pages.
_PAGES = {
    "en": {
        "NICO | Comprehensive client review | automated draft": {
            "AUTOMATED DRAFT | HUMAN DECISION PENDING | CLIENT DELIVERY BLOCKED":
                "AUTOMATED FINAL | HUMAN DECISION PENDING | REQUESTER DELIVERY AUTHORIZED",
        },
        "NICO · compact finding register · automated draft": {},
        "NICO | exact-artifact review package | automated draft": {
            "REVIEW PACKAGE READY · HUMAN APPROVAL PENDING · CLIENT DELIVERY BLOCKED":
                "HUMAN APPROVAL PENDING · REQUESTER DELIVERY AUTHORIZED",
            "Client delivery: Blocked": "Requester delivery: Authorized",
            "Automation cannot change this package to APPROVED FINAL or CLIENT DELIVERY AUTHORIZED.":
                "The requester delivery certificate grants no human approval.",
        },
    },
    "es-MX": {
        "NICO | revisión integral del cliente | borrador automatizado": {
            "BORRADOR AUTOMATIZADO | DECISIÓN HUMANA PENDIENTE | ENTREGA BLOQUEADA":
                "FINAL AUTOMATIZADO | DECISIÓN HUMANA PENDIENTE | ENTREGA AUTORIZADA",
        },
        "NICO · registro compacto de hallazgos · borrador automatizado": {},
        "NICO | paquete de revisión del artefacto exacto | borrador automatizado": {
            "PAQUETE DE REVISIÓN LISTO · APROBACIÓN HUMANA PENDIENTE · ENTREGA AL CLIENTE BLOQUEADA":
                "APROBACIÓN HUMANA PENDIENTE · ENTREGA AL SOLICITANTE AUTORIZADA",
            "Entrega al cliente: Bloqueada": "Entrega al solicitante: Autorizada",
            "La automatización no puede cambiar este paquete a FINAL APROBADO ni ENTREGA AL CLIENTE AUTORIZADA.":
                "El certificado de entrega al solicitante no concede aprobación humana.",
        },
    },
}


def native_page_labels(lines, locale):
    draft, final = (("automated draft", "automated final") if locale == "en"
                    else ("borrador automatizado", "informe automatizado final"))
    replacements = {}
    for footer, labels in _PAGES[locale].items():
        updated = footer.removesuffix(draft) + final
        if footer in lines:
            replacements[footer] = updated
        if footer in lines or updated in lines:
            replacements.update({old: new for old, new in labels.items() if old in lines})
    return replacements
