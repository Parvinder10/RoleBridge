import os
from collections.abc import Generator
from pathlib import Path

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from alembic import command
from app.core.database import get_db
from app.core.rate_limit import login_backoff, rate_limiter
from app.core.security import hash_password
from app.main import create_app
from app.models.identity import Role, RoleName, User, UserRole


@pytest.fixture(scope="session")
def db_url(tmp_path_factory: pytest.TempPathFactory) -> str:
    env_url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if env_url and env_url.startswith("postgresql"):
        return env_url
    db_file = tmp_path_factory.mktemp("db") / "test_rolebridge.sqlite3"
    return f"sqlite:///{db_file.as_posix()}"


@pytest.fixture(scope="session")
def engine(db_url: str):
    from app.core.config import get_settings

    os.environ["DATABASE_URL"] = db_url
    get_settings.cache_clear()
    backend_dir = Path(__file__).resolve().parent.parent
    alembic_cfg = Config(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(alembic_cfg, "head")

    connect_args = {"check_same_thread": False} if db_url.startswith("sqlite") else {}
    eng = create_engine(db_url, connect_args=connect_args)
    yield eng
    eng.dispose()


@pytest.fixture()
def db_session(engine) -> Generator[Session, None, None]:
    TestingSessionLocal = sessionmaker(
        bind=engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture(autouse=True)
def _reset_rate_limiters() -> Generator[None, None, None]:
    rate_limiter.clear()
    login_backoff.clear()
    yield
    rate_limiter.clear()
    login_backoff.clear()


@pytest.fixture()
def client(db_session: Session) -> Generator[TestClient, None, None]:
    app = create_app()

    def _override_get_db():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as c:
        yield c


def create_user_with_role(db: Session, *, email: str, password: str, role_name: RoleName) -> User:
    from sqlalchemy import select

    existing = db.scalar(select(User).where(User.email == email))
    if existing is not None:
        return existing

    role = db.scalar(select(Role).where(Role.name == role_name.value))
    assert role is not None, f"Role {role_name.value} not seeded"
    user = User(email=email, password_hash=hash_password(password))
    db.add(user)
    db.flush()
    db.add(UserRole(user_id=user.id, role_id=role.id))
    db.commit()
    db.refresh(user)
    return user
