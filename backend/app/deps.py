import hmac
import uuid
from dataclasses import dataclass

import jwt
from fastapi import Depends, Header, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from fastapi.security.utils import get_authorization_scheme_param
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import User, UserRole

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login")


@dataclass(frozen=True)
class N8NServicePrincipal:
    """Identidad de servicio autenticada de n8n."""

    name: str = "n8n"


def _credentials_exception() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Credenciales invalidas",
        headers={"WWW-Authenticate": "Bearer"},
    )


def _parse_uuid_subject(sub: object) -> uuid.UUID | None:
    """UUID del claim `sub`, o None si no es un string con formato UUID.

    Exige un str: un `sub` ausente, nulo, numerico, booleano, lista u objeto no es un UUID (las
    versiones de PyJWT anteriores a 2.10 no lo comprueban; requirements.txt admite >=2.7).
    uuid.UUID() tolera ademas llaves, el prefijo URN (`urn:uuid:`) y la forma sin guiones, pero
    no espacios exteriores ni guiones bajos; la app solo emite la forma canonica 8-4-4-4-12
    (str(user.id)), asi que solo esa se acepta (en mayusculas o minusculas).
    """
    if not isinstance(sub, str):
        return None
    try:
        parsed = uuid.UUID(sub)
    except ValueError:
        return None
    if str(parsed) != sub.lower():
        return None
    return parsed


def authenticate_jwt_user(token: str, db: Session) -> User:
    """Valida un JWT y devuelve el usuario humano al que pertenece (seccion 10.1 del spec).

    Es la unica implementacion de la validacion: la usan get_current_user (rutas humanas) y
    require_service_identity (para distinguir un JWT invalido, 401, de uno valido sin permiso,
    403). Firma, expiracion, `sub` con formato UUID y existencia del usuario: cualquier fallo es
    401. La consulta a la base de datos no se envuelve en ningun try: un error de infraestructura
    se propaga (500) y nunca se convierte en un error de autenticacion.
    """
    try:
        payload = jwt.decode(
            token, settings.jwt_secret, algorithms=[settings.jwt_algorithm]
        )
    except jwt.PyJWTError:
        raise _credentials_exception()

    user_id = _parse_uuid_subject(payload.get("sub"))
    if user_id is None:
        raise _credentials_exception()

    user = db.query(User).filter(User.id == user_id).first()
    if user is None:
        raise _credentials_exception()
    return user


def extract_bearer_token(authorization: str) -> str | None:
    """Token de una cabecera `Authorization: Bearer <JWT>`, o None si la forma no es valida.

    Mismo analisis que OAuth2PasswordBearer (get_current_user): el esquema no distingue
    mayusculas de minusculas. Una cabecera vacia, un esquema distinto de Bearer o un Bearer sin
    token devuelven None (credencial invalida, seccion 10.1).
    """
    scheme, token = get_authorization_scheme_param(authorization)
    if scheme.lower() != "bearer" or not token:
        return None
    return token


def get_current_user(
    token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)
) -> User:
    return authenticate_jwt_user(token, db)


def require_admin_identity(current_user: User = Depends(get_current_user)) -> User:
    """Ruta humana restringida a admin (secciones 7, 10.2 y 10.4): solo un JWT de admin continua.

    Reutiliza get_current_user, que solo lee `Authorization`: no declara ni lee X-N8N-API-Key, asi
    que la API key de servicio se ignora siempre (sola: 401; junto a un JWT se evalua solo el JWT) y
    la identidad de servicio no tiene permiso aqui. No sustituye a require_admin_or_service_identity
    (rutas dobles, que si admiten la identidad de servicio) ni modifica get_current_user.

    Resolucion: credencial ausente o invalida, 401 (la dependencia anterior); JWT valido de un
    usuario cuyo rol no es `admin`, 403. Es una lista de permitidos: solo `UserRole.admin` pasa, de
    modo que un driver (con o sin Driver asociado) y cualquier rol desconocido, o uno que se anada
    sin actualizar este contrato, reciben 403 sin heredar permisos. Como es una dependencia, el rol
    se decide antes de que la ruta consulte el recurso: un usuario que no es admin recibe el mismo
    403 exista o no el pedido, y el 404 solo lo ve un admin. Devuelve el usuario admin.
    """
    if current_user.role != UserRole.admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Esta ruta esta reservada a administradores",
        )
    return current_user


def get_n8n_service(
    x_n8n_api_key: str | None = Header(
        default=None, alias="X-N8N-API-Key"
    ),
) -> N8NServicePrincipal:
    """Autentica exclusivamente la identidad de servicio n8n."""

    # Sin clave presentada es 401 aunque el servidor no tenga N8N_API_KEY configurada: no se
    # revela la configuracion a quien no presenta una clave (seccion 10.4).
    if x_n8n_api_key is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Credenciales de servicio invalidas",
        )

    configured_key = settings.n8n_api_key

    # Si el servidor no tiene configurada la credencial, falla de forma cerrada.
    if not configured_key or not configured_key.strip():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Autenticacion de servicio no configurada",
        )

    if not hmac.compare_digest(
        x_n8n_api_key.encode("utf-8"),
        configured_key.encode("utf-8"),
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Credenciales de servicio invalidas",
        )

    return N8NServicePrincipal()


def require_service_identity(
    authorization: str | None = Header(default=None),
    x_n8n_api_key: str | None = Header(default=None, alias="X-N8N-API-Key"),
    db: Session = Depends(get_db),
) -> N8NServicePrincipal:
    """Ruta de servicio (seccion 10.4): solo la identidad de servicio de n8n puede continuar.

    La presencia de cada cabecera se decide por `is not None`, no por su valor: una cabecera
    vacia es una credencial presentada (invalida), no una ausente. Precedencia exacta:

    1. Authorization y X-N8N-API-Key presentes a la vez (aunque vacias): 401, ambigua; no se
       evalua ninguna de las dos.
    2. Solo X-N8N-API-Key: 503 si N8N_API_KEY no esta configurada, 401 si no coincide; si
       coincide, devuelve la identidad de servicio.
    3. Solo Authorization: forma invalida o JWT invalido o expirado, 401; JWT valido (admin o
       driver, es una identidad humana), 403. Ningun usuario humano ejecuta una ruta de servicio.
    4. Ninguna credencial: 401, tambien sin N8N_API_KEY configurada.
    """
    if authorization is not None and x_n8n_api_key is not None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Credenciales ambiguas: envie Authorization o X-N8N-API-Key, no ambas",
        )

    if x_n8n_api_key is not None:
        return get_n8n_service(x_n8n_api_key=x_n8n_api_key)

    if authorization is not None:
        token = extract_bearer_token(authorization)
        if token is None:
            raise _credentials_exception()
        authenticate_jwt_user(token, db)  # 401 si el JWT no es valido
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Esta ruta esta reservada a la identidad de servicio de n8n",
        )

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Credenciales de servicio invalidas",
    )


def require_admin_or_service_identity(
    authorization: str | None = Header(default=None),
    x_n8n_api_key: str | None = Header(default=None, alias="X-N8N-API-Key"),
    db: Session = Depends(get_db),
) -> User | N8NServicePrincipal:
    """Ruta doble (seccion 10.4): la ejecuta un admin (JWT) o la identidad de servicio (API key).

    Devuelve el usuario admin o la identidad de servicio autenticados. No sustituye a
    get_current_user (rutas humanas) ni a require_service_identity (rutas solo de servicio): cada
    una conserva su contrato. Igual que esta ultima, la presencia de cada cabecera se decide por
    `is not None`, no por su valor: una cabecera vacia es una credencial presentada (invalida), no
    una ausente. Precedencia exacta:

    1. Authorization y X-N8N-API-Key presentes a la vez (aunque vacias): 401, ambigua; no se
       evalua ninguna de las dos.
    2. Solo X-N8N-API-Key: 503 si N8N_API_KEY no esta configurada, 401 si no coincide; si
       coincide, devuelve la identidad de servicio.
    3. Solo Authorization: forma invalida o JWT invalido o expirado, 401; JWT valido de un admin,
       devuelve el usuario; JWT valido de cualquier otro rol (driver), 403.
    4. Ninguna credencial: 401, tambien sin N8N_API_KEY configurada.

    La API key solo es valida para las operaciones que la seccion 10.2 concede al servicio; que la
    operacion concreta de la ruta este permitida al servicio es responsabilidad de la ruta.
    """
    if authorization is not None and x_n8n_api_key is not None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Credenciales ambiguas: envie Authorization o X-N8N-API-Key, no ambas",
        )

    if x_n8n_api_key is not None:
        return get_n8n_service(x_n8n_api_key=x_n8n_api_key)

    if authorization is not None:
        token = extract_bearer_token(authorization)
        if token is None:
            raise _credentials_exception()
        user = authenticate_jwt_user(token, db)  # 401 si el JWT no es valido
        if user.role != UserRole.admin:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Esta ruta esta reservada a administradores y a la identidad de servicio de n8n",
            )
        return user

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Credenciales invalidas",
    )
