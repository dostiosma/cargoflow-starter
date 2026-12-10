from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.auth import create_access_token, verify_password
from app.database import get_db
from app.deps import get_current_user
from app.models import Driver, User, UserRole
from app.schemas import LoginRequest, MeOut, TokenResponse

router = APIRouter(prefix="/api/auth", tags=["auth"])

# Lista de permitidos de GET /api/auth/me (spec secciones 7 y 10.4): solo estos dos roles reciben su contexto.
# Cualquier otro rol de un usuario autenticado es 403, sin heredar permisos de ninguno de los dos.
ME_ALLOWED_ROLES = (UserRole.admin, UserRole.driver)
ME_FORBIDDEN_DETAIL = "Su rol no tiene acceso a este recurso"


@router.post("/login", response_model=TokenResponse)
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == payload.email).first()
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Email o contrasena incorrectos",
        )
    token, expires_in = create_access_token(subject=str(user.id))
    return TokenResponse(access_token=token, expires_in=expires_in)


@router.get("/me", response_model=MeOut)
def me(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    # El rol se comprueba ANTES de consultar Driver (lista de permitidos): un rol que no es admin ni driver
    # recibe 403 sin leer ninguna otra tabla. Un driver sin Driver asociado SI esta permitido: recibe 200
    # con driver_id null (spec seccion 7).
    if current_user.role not in ME_ALLOWED_ROLES:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=ME_FORBIDDEN_DETAIL)

    # Relacion User -> Driver 1:1 (spec seccion 6, UNIQUE drivers.user_id).
    # scalar() devuelve None si el usuario no tiene Driver; si hubiera mas de una
    # fila falla en voz alta (MultipleResultsFound) en lugar de elegir una en silencio.
    driver_id = db.query(Driver.id).filter(Driver.user_id == current_user.id).scalar()
    return MeOut(
        id=current_user.id,
        email=current_user.email,
        role=current_user.role,
        driver_id=driver_id,
    )
