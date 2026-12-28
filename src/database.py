import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import DateTime, Integer, String, Text, create_engine, desc, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from src.exceptions import TechnicalError

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    """Clase base declarativa de SQLAlchemy."""


class ProcessedPost(Base):
    """Registro persistido de cada mensaje procesado exitosamente."""

    __tablename__ = "processed_posts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    message_id: Mapped[str] = mapped_column(
        String(128), unique=True, nullable=False, index=True
    )
    correlation_id: Mapped[str] = mapped_column(
        String(128), nullable=False, index=True
    )
    post_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )


class PostRepository:
    """Repositorio transaccional con garantía de idempotencia a nivel de base de datos."""

    def __init__(self, database_url: str) -> None:
        self.engine = create_engine(
            database_url,
            pool_pre_ping=True,
            future=True,
        )
        self._session_factory = sessionmaker(
            bind=self.engine,
            expire_on_commit=False,
            class_=Session,
        )

    def init_schema(self) -> None:
        """Crea las tablas si no existen."""
        try:
            Base.metadata.create_all(self.engine)
            logger.info("Esquema de base de datos verificado correctamente")
        except SQLAlchemyError as exc:
            raise TechnicalError(
                f"No se pudo inicializar el esquema de base de datos: {exc}",
                error_code="DB_INIT_ERROR",
            ) from exc

    def save_post_idempotent(
        self,
        *,
        message_id: str,
        correlation_id: str,
        post_data: dict[str, Any],
    ) -> bool:
        """
        Inserta el post de forma idempotente usando message_id como clave única.

        Retorna:
            True si se insertó un nuevo registro.
            False si el message_id ya existía (mensaje duplicado, no escribe dos veces).
        """
        values = {
            "message_id": message_id,
            "correlation_id": correlation_id,
            "post_id": int(post_data["id"]),
            "user_id": int(post_data["userId"]),
            "title": str(post_data["title"]),
            "body": str(post_data["body"]),
            "processed_at": datetime.now(timezone.utc),
        }

        dialect = self.engine.dialect.name
        if dialect == "postgresql":
            stmt = (
                pg_insert(ProcessedPost)
                .values(**values)
                .on_conflict_do_nothing(index_elements=["message_id"])
                .returning(ProcessedPost.id)
            )
        elif dialect == "sqlite":
            stmt = (
                sqlite_insert(ProcessedPost)
                .values(**values)
                .on_conflict_do_nothing(index_elements=["message_id"])
                .returning(ProcessedPost.id)
            )
        else:
            raise TechnicalError(
                f"Dialecto de base de datos no soportado para idempotencia: {dialect}",
                error_code="DB_UNSUPPORTED_DIALECT",
            )

        try:
            with self._session_factory() as session:
                result = session.execute(stmt)
                inserted_id = result.scalar_one_or_none()
                session.commit()
                return inserted_id is not None
        except SQLAlchemyError as exc:
            raise TechnicalError(
                f"Error técnico persistiendo post en base de datos: {exc}",
                error_code="DB_WRITE_ERROR",
            ) from exc

    def exists_message(self, message_id: str) -> bool:
        """Consulta rápida para verificar si un message_id ya fue procesado."""
        try:
            with self._session_factory() as session:
                stmt = text(
                    "SELECT 1 FROM processed_posts WHERE message_id = :message_id LIMIT 1"
                )
                return (
                    session.execute(stmt, {"message_id": message_id}).scalar_one_or_none()
                    is not None
                )
        except SQLAlchemyError as exc:
            raise TechnicalError(
                f"Error técnico consultando idempotencia en base de datos: {exc}",
                error_code="DB_READ_ERROR",
            ) from exc

    def list_recent_posts(self, limit: int = 25) -> list[dict[str, Any]]:
        """Retorna los últimos posts persistidos para el dashboard operativo."""
        try:
            with self._session_factory() as session:
                stmt = (
                    select(ProcessedPost)
                    .order_by(desc(ProcessedPost.processed_at))
                    .limit(limit)
                )
                rows = session.execute(stmt).scalars().all()
                return [
                    {
                        "id": row.id,
                        "message_id": row.message_id,
                        "correlation_id": row.correlation_id,
                        "post_id": row.post_id,
                        "user_id": row.user_id,
                        "title": row.title,
                        "processed_at": row.processed_at.isoformat(),
                    }
                    for row in rows
                ]
        except SQLAlchemyError as exc:
            raise TechnicalError(
                f"Error técnico consultando registros recientes: {exc}",
                error_code="DB_LIST_ERROR",
            ) from exc

    def count_posts(self) -> int:
        """Retorna el total real de registros únicos persistidos en base de datos."""
        try:
            with self._session_factory() as session:
                stmt = select(func.count(ProcessedPost.id))
                return int(session.execute(stmt).scalar_one())
        except SQLAlchemyError as exc:
            raise TechnicalError(
                f"Error técnico contando registros persistidos: {exc}",
                error_code="DB_COUNT_ERROR",
            ) from exc

    def check_connection(self) -> bool:
        """Verifica conectividad activa con la base de datos para /health/ready."""
        try:
            with self.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return True
        except SQLAlchemyError:
            return False

    def close(self) -> None:
        """Libera el pool de conexiones al apagar el servicio."""
        self.engine.dispose()