"""Contrato de rutas del Master Spec frente al codigo (Bloque 2E-7; secciones 7, 10.2, 10.4 y 14).

No es una suite (pytest no lo colecta): lo importan test_route_inventory.py y test_authorization_sweeps.py, que
comparten tres cosas:

1. El parseo del CARGOFLOW_MASTER_SPEC.md REAL del repositorio: la tabla de operaciones de la seccion 7, la matriz
   de autorizacion de la seccion 10.2 y la tabla de las cuatro operaciones de la identidad de servicio. Nada se
   copia a una lista a mano: si el spec cambia, cambia lo que las pruebas comprueban.
2. La recoleccion de las rutas REALMENTE registradas en FastAPI, con su multiplicidad y con la dependencia de
   identidad de cada una. Se hace con el mismo recorrido que genera OpenAPI (las rutas incluidas en OpenAPI) y no
   leyendo el dict `paths` del esquema, porque ese dict colapsa un metodo y una ruta registrados dos veces y los
   haria invisibles; tampoco cuenta /docs, /redoc ni /openapi.json, que no son rutas de la API.
3. `inventory_problems`: la comparacion bidireccional. Devuelve los problemas por categoria; las pruebas reales
   exigen que todas esten vacias y las pruebas de la propia comprobacion las alteran a proposito para demostrar
   que cada categoria detecta lo que dice detectar.

Los nombres de los parametros de ruta se normalizan a {id}: el spec usa `{id}` y FastAPI `{order_id}`,
`{shipment_id}`, etc.
"""

import re
import warnings
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from fastapi.openapi import utils as openapi_utils

from app.deps import (
    get_current_user,
    get_n8n_service,
    require_admin_identity,
    require_admin_or_service_identity,
    require_service_identity,
)

SPEC_PATH = Path(__file__).resolve().parents[2] / "CARGOFLOW_MASTER_SPEC.md"
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")

# Unica operacion que el spec puede declarar «no implementada» sin que exista en el codigo (secciones 3, 7 y 10.2).
REPORTS_DAILY = ("GET", "/api/reports/daily")
NOT_IMPLEMENTED = re.compile(r"no implementada", re.IGNORECASE)

SECTION_7_HEADER = ["Método", "Ruta", "Descripción", "Usado por"]
MATRIX_HEADER = ["Operación", "Público", "admin", "driver", "Identidad de servicio"]
SERVICE_HEADER = ["Operación", "Permiso", "Usada por"]

# Valores que la matriz admite en cada columna (seccion 10.2). El de la identidad de servicio admite ademas una
# restriccion que empieza por «Solo» (GET /api/shipments con status=pending o status=in_transit).
PUBLIC_VALUES = {"Sí", "No"}
HUMAN_VALUES = {"Sí", "No", "Propios", "Por definir", "—"}

# Las dependencias de identidad de las rutas (app/deps.py) y el nombre con que se informan.
IDENTITY_DEPENDENCIES = {
    get_current_user: "get_current_user",
    require_admin_identity: "require_admin_identity",
    require_admin_or_service_identity: "require_admin_or_service_identity",
    require_service_identity: "require_service_identity",
    get_n8n_service: "get_n8n_service",
}

# Categorias de `inventory_problems`.
KINDS = (
    "spec_duplicates",  # una operacion repetida dentro de la seccion 7 o de la matriz
    "spec_mismatch",  # la seccion 7 y la matriz no listan exactamente las mismas operaciones
    "unimplemented",  # lo «no implementado» del spec no es exactamente GET /api/reports/daily
    "undocumented",  # una ruta registrada que el spec no documenta (o que marca como no implementada)
    "missing",  # una operacion documentada e implementada que no esta registrada
    "registered_duplicates",  # el mismo metodo y ruta registrados dos veces
    "policy",  # una fila sin politica explicita o una ruta cuya dependencia no cumple su fila
    "service_contract",  # la tabla de las cuatro operaciones de servicio no cuadra con la matriz
)

Operation = tuple  # (METODO, ruta normalizada)


def normalize_path(path):
    return re.sub(r"\{[^}]+\}", "{id}", path.strip())


def fmt(operation):
    return f"{operation[0]} {operation[1]}"


# ---------------------------------------------------------------------------------------- parseo del spec


@dataclass(frozen=True)
class SpecEntry:
    method: str
    path: str  # normalizada
    description: str
    used_by: str

    @property
    def operation(self):
        return (self.method, self.path)


@dataclass(frozen=True)
class MatrixRow:
    method: str
    path: str  # normalizada
    public: str
    admin: str
    driver: str
    service: str

    @property
    def operation(self):
        return (self.method, self.path)


@dataclass(frozen=True)
class ServiceOperation:
    method: str
    path: str  # normalizada
    query: str | None  # p. ej. "status=pending"
    permission: str = "Sí"  # la celda «Permiso» de la fila: la tabla solo puede listar operaciones autorizadas

    @property
    def operation(self):
        return (self.method, self.path)


def _cells(line):
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _heading_range(lines, heading, stop):
    start = next((i for i, line in enumerate(lines) if re.match(heading, line)), None)
    if start is None:
        raise AssertionError(f"el spec no tiene la seccion {heading!r}")
    for end in range(start + 1, len(lines)):
        if re.match(stop, lines[end]):
            return lines[start + 1 : end]
    return lines[start + 1 :]


def _table_rows(lines, header):
    """Filas (listas de celdas) de la tabla Markdown cuya cabecera es exactamente `header`."""
    for i, line in enumerate(lines):
        if line.lstrip().startswith("|") and _cells(line) == header:
            assert re.match(r"^\|[-| :]+\|$", lines[i + 1].strip()), "falta la linea separadora de la tabla"
            rows = []
            for row in lines[i + 2 :]:
                if not row.lstrip().startswith("|"):
                    break
                rows.append(_cells(row))
            return rows
    raise AssertionError(f"no se encontro la tabla con cabecera {header}")


def parse_section_7(text):
    lines = _heading_range(text.splitlines(), r"^## 7\. ", r"^#{1,3} ")
    entries = []
    for cells in _table_rows(lines, SECTION_7_HEADER):
        method, path = cells[0], cells[1]
        # La descripcion es libre: puede contener «|», asi que se toma todo lo que hay entre la ruta y la ultima celda.
        if method not in METHODS or not path.startswith("/") or len(cells) < 4:
            raise AssertionError(f"fila de la seccion 7 no reconocida: {cells}")
        entries.append(SpecEntry(method, normalize_path(path), " | ".join(cells[2:-1]), cells[-1]))
    return entries


def parse_matrix(text):
    lines = _heading_range(text.splitlines(), r"^### 10\.2 ", r"^### 10\.3 ")
    rows = []
    for cells in _table_rows(lines, MATRIX_HEADER):
        match = re.match(r"^`(GET|POST|PUT|PATCH|DELETE) (/\S*)`$", cells[0])
        if not match or len(cells) != 5:
            raise AssertionError(f"fila de la matriz no reconocida: {cells}")
        rows.append(MatrixRow(match.group(1), normalize_path(match.group(2)), *cells[1:]))
    return rows


def parse_service_operations(text):
    lines = _heading_range(text.splitlines(), r"^### 10\.2 ", r"^### 10\.3 ")
    operations = []
    for cells in _table_rows(lines, SERVICE_HEADER):
        match = re.match(r"^`(GET|POST|PUT|PATCH|DELETE) (/[^\s?`]*)(?:\?([^\s`]+))?`$", cells[0])
        if not match or len(cells) != 3:
            raise AssertionError(f"fila de la tabla de servicio no reconocida: {cells}")
        operations.append(ServiceOperation(match.group(1), normalize_path(match.group(2)), match.group(3), cells[1]))
    return operations


def unimplemented_operations(section7):
    """Operaciones que la tabla de la seccion 7 declara expresamente «no implementada»."""
    return {entry.operation for entry in section7 if NOT_IMPLEMENTED.search(entry.description)}


def service_kind(cell):
    """Como trata la matriz a la identidad de servicio en una fila: yes, no, na (publica) o restricted."""
    if cell == "Sí":
        return "yes"
    if cell == "No":
        return "no"
    if cell == "—":
        return "na"
    if cell.startswith("Solo"):
        return "restricted"
    return "unknown"


# ------------------------------------------------------------------------------ politica -> dependencia

UNMAPPED = object()


def expected_identity(row):
    """La dependencia de identidad que implementa la politica de una fila, o None si la fila es publica.

    Es la unica traduccion fija entre el spec y el codigo (seccion 10.4: rutas humanas, dobles y de servicio):
    una combinacion que no figura aqui no tiene dependencia definida y la comprobacion la senala, en vez de dar
    por buena cualquier dependencia.
    """
    if row.public == "Sí":
        return None
    table = {
        ("Sí", "No", "no"): "require_admin_identity",  # solo admin
        ("Sí", "Sí", "no"): "get_current_user",  # admin y driver
        ("Sí", "Propios", "no"): "get_current_user",  # admin y driver con propiedad (la comprueba la ruta)
        ("Sí", "No", "yes"): "require_admin_or_service_identity",  # ruta doble
        ("Sí", "No", "restricted"): "require_admin_or_service_identity",  # ruta doble con restriccion
        ("No", "No", "yes"): "require_service_identity",  # ruta de servicio
    }
    return table.get((row.admin, row.driver, service_kind(row.service)), UNMAPPED)


def row_vocabulary_problems(row):
    """Una fila tiene politica explicita si cada columna tiene un valor del vocabulario del spec."""
    issues = []
    if row.public not in PUBLIC_VALUES:
        issues.append(f"Público «{row.public}» no es Sí ni No")
    for name, value in (("admin", row.admin), ("driver", row.driver)):
        if value not in HUMAN_VALUES:
            issues.append(f"{name} «{value}» no esta en el vocabulario de la matriz")
    if service_kind(row.service) == "unknown":
        issues.append(f"Identidad de servicio «{row.service}» no esta en el vocabulario de la matriz")
    cells = (row.admin, row.driver, row.service)
    if row.public == "Sí" and any(cell != "—" for cell in cells):
        issues.append("una operacion publica no aplica a ninguna identidad (—)")
    if row.public == "No" and any(cell == "—" for cell in cells):
        issues.append("una operacion protegida tiene que decidir cada identidad: ninguna puede ser —")
    return issues


# --------------------------------------------------------------------------- rutas registradas en FastAPI


@dataclass(frozen=True)
class RegisteredRoute:
    method: str
    path: str  # normalizada
    identity: tuple  # nombres de las dependencias de identidad directas de la ruta

    @property
    def operation(self):
        return (self.method, self.path)


def collect_registered_routes(application):
    """Las rutas incluidas en OpenAPI, una entrada por metodo y ruta REGISTRADOS (con multiplicidad).

    Se intercepta get_openapi_path, que get_openapi llama una vez por cada ruta registrada de la API: asi un metodo y
    una ruta registrados dos veces aparecen dos veces (el dict `paths` del esquema los fundiria en uno) y las
    rutas que no son de la API (/docs, /redoc, /openapi.json) o que no se incluyen en OpenAPI nunca aparecen.
    """
    seen = []
    real = openapi_utils.get_openapi_path

    def spy(*args, **kwargs):
        route = kwargs["route"] if "route" in kwargs else args[0]
        if route.include_in_schema:
            seen.append(route)
        return real(*args, **kwargs)

    openapi_utils.get_openapi_path = spy
    try:
        with warnings.catch_warnings():
            # Un metodo y una ruta registrados dos veces hacen que FastAPI avise de «Duplicate Operation ID»:
            # es justo lo que esta comprobacion informa como problema, no hace falta que ensucie la salida.
            warnings.simplefilter("ignore")
            openapi_utils.get_openapi(title="inventario", version="0", routes=application.routes)
    finally:
        openapi_utils.get_openapi_path = real

    registered = []
    for route in seen:
        identity = tuple(
            IDENTITY_DEPENDENCIES[dependency.call]
            for dependency in route.dependant.dependencies
            if dependency.call in IDENTITY_DEPENDENCIES
        )
        for method in sorted(route.methods):
            registered.append(RegisteredRoute(method, normalize_path(route.path_format), identity))
    return registered


# ------------------------------------------------------------------------------------ la comparacion


# Una restriccion de la matriz nombra cada valor que autoriza como `parametro=valor` (p. ej. `status=pending`). Se
# extraen de la celda real, sin conocer de antemano ni el parametro ni los valores.
CONSTRAINT = re.compile(r"\b[A-Za-z_]+=[A-Za-z0-9_.\-]+")


def service_constraints(cell):
    """Los `parametro=valor` que una celda «Solo ...» de la columna de servicio de la matriz autoriza."""
    return sorted(set(CONSTRAINT.findall(cell)))


def _service_label(key):
    method, path, query = key
    return f"{method} {path}" + (f"?{query}" if query else "")


def service_contract_problems(matrix, service_operations):
    """La columna «Identidad de servicio» de la matriz y la tabla de las cuatro operaciones dicen EXACTAMENTE lo mismo.

    Se compara el conjunto de (metodo, ruta, query) que autoriza cada una, extraido de las dos tablas reales:
    - la matriz autoriza «Sí» (operacion sin query) o «Solo `a=x` o `a=y`» (una operacion por cada valor nombrado);
    - la tabla lista una operacion por fila, con o sin query.
    Cualquier diferencia, en un sentido o en el otro, es un problema: un valor autorizado solo en la matriz, un valor
    listado solo en la tabla, una operacion «Sí» que la tabla restringe con una query, una operacion restringida que la
    tabla lista sin query, una operacion marcada «No» o «—» que figura en la tabla. Ademas se senalan las filas
    duplicadas de la tabla, una fila cuyo permiso no es «Sí» y las discrepancias en el numero de operaciones.
    """
    problems = []
    listed = Counter((operation.method, operation.path, operation.query) for operation in service_operations)

    # La tabla en si: sin duplicados y solo operaciones autorizadas.
    for key, count in sorted(listed.items(), key=str):
        if count > 1:
            problems.append(f"{_service_label(key)} aparece {count} veces en la tabla de servicio")
    for operation in service_operations:
        if not operation.permission.startswith("Sí"):
            problems.append(
                f"{_service_label((operation.method, operation.path, operation.query))}: la tabla de servicio solo lista "
                f"operaciones autorizadas y el permiso de esta fila es «{operation.permission}»"
            )

    # Lo que la matriz autoriza a la identidad de servicio.
    rows = {row.operation: row for row in matrix}
    authorized = set()
    for row in matrix:
        kind = service_kind(row.service)
        if kind == "yes":
            authorized.add((row.method, row.path, None))
        elif kind == "restricted":
            constraints = service_constraints(row.service)
            if not constraints:
                problems.append(
                    f"{fmt(row.operation)}: la restriccion de la matriz «{row.service}» no se puede interpretar "
                    "(tiene que nombrar cada valor autorizado como `parametro=valor`)"
                )
            authorized.update((row.method, row.path, constraint) for constraint in constraints)

    # La comparacion exacta, en los dos sentidos.
    for key in sorted(authorized - set(listed), key=str):
        if key[2]:
            reason = "la matriz autoriza este valor a la identidad de servicio y la tabla de servicio no lo lista"
        else:
            reason = "la matriz le da permiso sin restriccion y la tabla de servicio no la lista sin query"
        problems.append(f"{_service_label(key)}: {reason}")
    for key in sorted(set(listed) - authorized, key=str):
        method, path, query = key
        row = rows.get((method, path))
        if row is None:
            reason = "la matriz no tiene esa operacion"
        else:
            kind = service_kind(row.service)
            if kind == "yes":
                reason = "la matriz le da permiso sin restriccion y la tabla la restringe con una query"
            elif kind == "restricted" and query is None:
                reason = f"la matriz la restringe a {service_constraints(row.service)} y la tabla la lista sin query"
            elif kind == "restricted":
                reason = f"la matriz no autoriza ese valor (solo {service_constraints(row.service)})"
            else:
                reason = f"la matriz marca «{row.service}» para la identidad de servicio"
        problems.append(f"{_service_label(key)}: figura en la tabla de servicio y {reason}")

    # El numero de operaciones: el spec fija cuatro, y la matriz y la tabla tienen que dar la misma cuenta.
    if len(service_operations) != 4:
        problems.append(f"el spec fija cuatro operaciones de servicio y la tabla tiene {len(service_operations)}")
    if len(authorized) != len(listed):
        problems.append(
            f"la matriz autoriza {len(authorized)} operaciones a la identidad de servicio y la tabla lista {len(listed)}"
        )
    return problems


def inventory_problems(spec_text, registered):
    """Compara el spec con las rutas registradas. Devuelve {categoria: [problema, ...]} (ver KINDS)."""
    problems = {kind: [] for kind in KINDS}
    section7 = parse_section_7(spec_text)
    matrix = parse_matrix(spec_text)
    service_operations = parse_service_operations(spec_text)
    if not section7:
        problems["spec_mismatch"].append("la tabla de la seccion 7 esta vacia")
    if not matrix:
        problems["spec_mismatch"].append("la matriz de la seccion 10.2 esta vacia")

    # 1. La seccion 7 y la matriz: sin repetidos y exactamente las mismas operaciones.
    operations_7 = [entry.operation for entry in section7]
    operations_matrix = [row.operation for row in matrix]
    for label, operations in (("la seccion 7", operations_7), ("la matriz 10.2", operations_matrix)):
        for operation, count in Counter(operations).items():
            if count > 1:
                problems["spec_duplicates"].append(f"{fmt(operation)} aparece {count} veces en {label}")
    set_7, set_matrix = set(operations_7), set(operations_matrix)
    for operation in sorted(set_7 - set_matrix):
        problems["spec_mismatch"].append(f"{fmt(operation)} esta en la seccion 7 y no en la matriz 10.2")
    for operation in sorted(set_matrix - set_7):
        problems["spec_mismatch"].append(f"{fmt(operation)} esta en la matriz 10.2 y no en la seccion 7")

    # 2. Lo unico que el spec puede declarar «no implementado» es GET /api/reports/daily.
    unimplemented = unimplemented_operations(section7)
    if unimplemented != {REPORTS_DAILY}:
        problems["unimplemented"].append(
            f"el spec marca como no implementado {sorted(map(fmt, unimplemented))} y solo puede ser {fmt(REPORTS_DAILY)}"
        )

    # 3. Las rutas registradas frente a las documentadas, en los dos sentidos.
    documented = set_7 | set_matrix
    counts = Counter(route.operation for route in registered)
    registered_operations = set(counts)
    for operation in sorted(registered_operations - documented):
        problems["undocumented"].append(f"{fmt(operation)} esta registrada y el spec no la documenta")
    for operation in sorted(registered_operations & unimplemented):
        problems["undocumented"].append(f"{fmt(operation)} esta registrada y el spec la marca como no implementada")
    for operation in sorted(documented - unimplemented - registered_operations):
        problems["missing"].append(f"{fmt(operation)} esta documentada como implementada y no esta registrada")
    for operation, count in sorted(counts.items()):
        if count > 1:
            problems["registered_duplicates"].append(f"{fmt(operation)} esta registrada {count} veces")

    # 4. Politica explicita y dependencia que la cumple.
    by_operation = {row.operation: row for row in matrix}
    for row in matrix:
        for issue in row_vocabulary_problems(row):
            problems["policy"].append(f"{fmt(row.operation)}: {issue}")
    for route in registered:
        row = by_operation.get(route.operation)
        if row is None:
            continue  # ya informada como no documentada
        expected = expected_identity(row)
        if expected is UNMAPPED:
            problems["policy"].append(
                f"{fmt(route.operation)}: la politica ({row.admin}/{row.driver}/{row.service}) no tiene dependencia definida"
            )
        elif expected is None and route.identity:
            problems["policy"].append(
                f"{fmt(route.operation)}: la matriz la declara publica y la ruta exige {list(route.identity)}"
            )
        elif expected is not None and route.identity != (expected,):
            problems["policy"].append(
                f"{fmt(route.operation)}: la matriz exige {expected} y la ruta declara {list(route.identity) or 'ninguna identidad'}"
            )

    problems["service_contract"].extend(service_contract_problems(matrix, service_operations))
    return problems
