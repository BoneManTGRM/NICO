"""Exact authored function-observation copy; opaque method/value tokens stay literal."""
from __future__ import annotations

import re

from nico.source_function_measurement_report_v1 import LIMITS, UNAVAILABLE
from nico.source_function_conformance_report_v1 import CONFORMANCE_LIMITATIONS
from nico.source_function_conformance_v1 import LIMITATIONS as CONFORMANCE_DETAILS

COPY_ES = {
    CONFORMANCE_LIMITATIONS: (
        'La velocidad de entrega no está establecida. La calificación requiere archivos elegibles de Python/JS/TS adquiridos completamente; C++ no compatible no recibe crédito. '
        'Los totales combinados son descriptivos. CC<=20 y nesting<=4 son marginales separados, sin inferencia conjunta. '
        'La dilución mediante funciones triviales puede aumentar la proporción sin reducir la carga de decisiones; nunca se debe inferir una mejora únicamente de la proporción.'
    ),
    CONFORMANCE_DETAILS: (
        'La conformidad de complejidad de funciones mide CC<=20 únicamente en funciones enumeradas; se excluye de la madurez general. '
        'No establece la calidad arquitectónica ni la velocidad de entrega. Los lenguajes utilizan reglas de conteo diferentes; los totales combinados son descriptivos. '
        'Nesting<=4 es una medida marginal separada; no puede inferirse conformidad conjunta de CC y anidamiento. '
        'La extracción de funciones auxiliares y la dilución mediante funciones triviales pueden aumentar el porcentaje sin reducir la carga de decisiones; nunca se debe inferir una mejora únicamente de la proporción. '
        'Las infracciones absolutas y sum(CC-1) permanecen visibles. Los residuos de inicializadores de módulos y clases y la carga de decisiones de todo el código fuente no están disponibles; no se enumeran las funciones lambda de Python. '
        'Las exclusiones existentes del código fuente quedan fuera de la población; C++ no compatible no recibe crédito. '
        'La calificación requiere un inventario elegible adquirido por completo; las exclusiones ambiguas basadas en contenido siguen sin estar disponibles. '
        'Los hashes de texto vinculan el código fuente proporcionado y decodificado, no los bytes originales del repositorio; la autenticidad depende de la persistencia confiable del servidor, no de una certificación criptográfica ni de la inmutabilidad de etapas completadas aplicada de forma independiente.'
    ),
    # Exact authored failure reason from source_function_conformance_v1.build_conformance.
    'A verified collection contract from trusted server persistence, complete bound acquisition and measured function histograms are required.':
        'Se requiere un contrato de recopilación verificado mediante persistencia confiable del servidor, adquisición vinculada completa e histogramas de funciones medidas.',
    'The persisted exact-source collection could not be independently verified.': 'No se pudo verificar de forma independiente la recopilación persistente del código fuente exacto.',
    'Exact-source function measurements are missing or could not be bound to this assessment.': 'Faltan mediciones de funciones del código fuente exacto o no se pudieron vincular a esta evaluación.',
    'Some eligible source was not acquired; repository-wide function conformance remains unavailable.': 'No se adquirió parte del código fuente elegible; la conformidad de funciones de todo el repositorio sigue sin estar disponible.',
    'Some eligible source lacks a complete verified parser measurement; repository-wide function conformance remains unavailable.': 'Parte del código fuente elegible no tiene una medición completa y verificada del analizador sintáctico; la conformidad de funciones de todo el repositorio sigue sin estar disponible.',
    'The exact source inventory was not complete; repository-wide function conformance remains unavailable.': 'El inventario exacto del código fuente no estaba completo; la conformidad de funciones de todo el repositorio sigue sin estar disponible.',
    'Conformance limitations': 'Limitaciones de conformidad',
    'Conformance qualification': 'Calificación de conformidad',
    LIMITS: (
        'Las observaciones se refieren únicamente a las funciones enumeradas en el código fuente proporcionado. '
        'La conformidad calificada con CC<=20 se informa por separado y se excluye de la madurez general; la calidad arquitectónica general sigue sin establecerse. '
        'Completo significa la población enumerada de un archivo, no la cobertura completa del repositorio. Las observaciones parciales del analizador sintáctico se informan por separado. '
        'La carga de decisiones de todo el código fuente y los residuos de inicializadores de módulos y clases no están disponibles; no se enumeran las funciones lambda de Python. '
        'Los lenguajes utilizan reglas de conteo diferentes. La extracción puede reducir la CC máxima sin reducir sum(CC-1); ninguna de las dos constituye una puntuación de calidad calibrada. '
        'Los conteos absolutos incluyen observaciones fuera de las 50 ubicaciones críticas principales conservadas; no se infieren ubicaciones adicionales. '
        'La interpretación existente del subconjunto puntuado, las ponderaciones, la puntuación de complejidad deshabilitada y el indicador indirecto de velocidad dependiente no cambian.'
    ),
    UNAVAILABLE: 'Mediciones de funciones no disponibles: ausentes, inválidas o sin vinculación independiente con este encargo, instantánea e inventario de código fuente.',
    'Function measurement availability': 'Disponibilidad de las mediciones de funciones',
    'Function measurement scope': 'Alcance de las mediciones de funciones',
    'Bound source observations; scoped conformance reported separately': 'Observaciones vinculadas al código fuente; conformidad del alcance informada por separado',
    'Supplied eligible source files': 'Archivos de código fuente elegibles proporcionados',
    'Complete observed files': 'Archivos observados completos',
    'Partial observed files': 'Archivos observados parciales',
    'Missing files': 'Archivos faltantes',
    'Unsupported files': 'Archivos no compatibles',
    'Enumerated functions': 'Funciones enumeradas',
    'Sum(CC-1) in enumerated functions': 'Suma(CC-1) en las funciones enumeradas',
    'Excluded from scope': 'Excluido del alcance',
    'Function-level complexity measurement completed with Python AST and bounded JavaScript/TypeScript function extraction; module aggregate complexity remains separately disclosed.':
        'La medición de complejidad por función se completó con AST de Python y extracción acotada de funciones de JavaScript/TypeScript; la complejidad agregada de módulos se sigue declarando por separado.',
}


_COMBINED = 'Function complexity conformance — combined descriptive totals'
_POPULATIONS = {'python / python_ast': 'python', 'javascript-typescript / typescript_compiler_ast': 'javascript-typescript'}
_RATIOS = {
    'Function complexity conformance — CC<=20': 'Conformidad de la complejidad de funciones — CC<=20',
    'Nesting<=4 conformance (separate marginal)': 'Conformidad del anidamiento <=4 (medida marginal separada)',
}
_SCOPE_LABELS = {
    'Status': 'Estado',
    'Limitations': 'Limitaciones',
    'Exact source SHA': 'SHA exacto del código fuente',
    'Supplied eligible source / complete observed files': 'Archivos elegibles proporcionados / observados por completo',
    'Partial observed / missing / unsupported files': 'Archivos observados parcialmente / faltantes / no compatibles',
}
_POPULATION_LABELS = {
    'Files': 'Archivos',
    'Functions (enumerated; measured: CC, NESTING, LOC)': 'Funciones enumeradas / medidas (CC, anidamiento, LOC)',
    'Missing functions (CC, NESTING, LOC)': 'Funciones sin medición de CC, anidamiento y LOC',
    'Combined descriptive totals': 'Totales descriptivos combinados',
    'CC>20 absolute violations': 'Número de incumplimientos (CC>20)',
    'Nesting>4 absolute violations': 'Número de incumplimientos (anidamiento >4)',
    **_RATIOS,
}


def measurement_table_copy_es(title: str, column: str | None, label: str | None, text: str) -> str | None:
    """Match only generated table positions. Short labels can also be literal client data."""
    if column is None and title == text == _COMBINED:
        return 'Conformidad de la complejidad de funciones — totales descriptivos combinados'
    if title in ('Function measurement scope', 'Function measurement availability'):
        return _SCOPE_LABELS.get(text) if column == 'Measure' else None
    kind, _, population = title.partition(': ')
    language = _POPULATIONS.get(population)
    if kind == 'Partial observed population (parser incomplete)' and language:
        return 'Archivos' if column == 'Measure' and text == 'Files' else None
    if title != _COMBINED and not (kind == 'Complete observed population' and language):
        return None
    if column == 'Measure':
        return _POPULATION_LABELS.get(text)
    if column != 'Value':
        return None
    if label in _RATIOS:
        match = re.fullmatch(r'([0-9]+ / [0-9]+) \((unavailable|not applicable)\)', text)
        if match:
            state = 'no disponible' if match[2] == 'unavailable' else 'no aplica'
            return f'{match[1]} ({state})'
    if language and label == 'Combined descriptive totals':
        if text == f'Identical to the {language} complete population above; values shown once.':
            return f'Los totales coinciden con los de la población completa de {language} indicada arriba. Se muestran una sola vez.'
    return None


def translate_function_measurement_copy(value: str) -> str | None:
    if value in COPY_ES:
        return COPY_ES[value]
    # integrate_conformance composes only these authored status bases. Do not
    # substring-replace arbitrary supplied prose that happens to mention them.
    for base in (UNAVAILABLE, 'Bound source observations; scoped conformance reported separately'):
        for state, label in (('unavailable', 'no disponible'), ('qualified', 'calificada'), ('not_applicable', 'no aplicable')):
            if value == base + '; function complexity conformance: ' + state:
                return COPY_ES[base] + '; conformidad de complejidad de funciones: ' + label
    if value == LIMITS + ' ' + CONFORMANCE_LIMITATIONS:
        return COPY_ES[LIMITS] + ' ' + COPY_ES[CONFORMANCE_LIMITATIONS]
    match = re.fullmatch(r'(CC|NESTING|LOC) (measured functions|missing functions|maximum)', value)
    if match:
        dimension = {'CC':'CC','NESTING':'ANIDAMIENTO','LOC':'LOC'}[match[1]]
        return {'measured functions':f'Funciones medidas de {dimension}',
                'missing functions':f'Funciones sin medición de {dimension}',
                'maximum':f'Máximo de {dimension}'}[match[2]]
    match = re.fullmatch(r'(CC|NESTING|LOC) at least ([0-9]+): functions', value)
    if match:
        dimension = {'CC':'CC','NESTING':'ANIDAMIENTO','LOC':'LOC'}[match[1]]
        return f'{dimension} de al menos {match[2]}: funciones'
    match = re.fullmatch(r'CC ([0-9]+): functions', value)
    if match:
        return f'CC {match[1]}: funciones'
    match = re.fullmatch(r'(CC distribution — )?(Complete observed population|Partial observed population \(parser incomplete\)): ([A-Za-z0-9_+.-]+) / ([A-Za-z0-9_+.-]+)', value)
    if match:
        prefix = 'Distribución de CC — ' if match[1] else ''
        population = 'Población observada completa' if match[2] == 'Complete observed population' else 'Población observada parcial (analizador sintáctico incompleto)'
        return f'{prefix}{population}: {match[3]} / {match[4]}'
    return None
