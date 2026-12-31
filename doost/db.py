from sqlalchemy import Select, String, cast, create_engine, delete, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .address import Address
from .models import Addresses, Base


def create_engine_and_session(db_path: str) -> tuple[Engine, sessionmaker[Session]]:
    """Open the DuckDB database, create the schema if needed and build a session factory.

    The database file is created automatically when the engine connects.

    Returns:
        A tuple of (engine, session_factory).
    """
    engine = create_engine(f"duckdb:///{db_path}")
    Base.metadata.create_all(engine)
    return engine, sessionmaker(engine, expire_on_commit=False)


def _contains(value: str) -> str:
    return f"%{value}%"


def _apply_filters(
    stmt: Select[Addresses],
    *,
    name: str | None = None,
    email: str | None = None,
    address: str | None = None,
    phone: str | None = None,
    mobile: str | None = None,
    birthday: str | None = None,
    custom: str | None = None,
    notes: str | None = None,
) -> Select[Addresses]:
    if name is not None:
        stmt = stmt.where(Addresses.name.ilike(_contains(name)))
    if email is not None:
        stmt = stmt.where(Addresses.email.ilike(_contains(email)))
    if address is not None:
        stmt = stmt.where(Addresses.address.ilike(_contains(address)))
    if phone is not None:
        stmt = stmt.where(Addresses.phone.ilike(_contains(phone)))
    if mobile is not None:
        stmt = stmt.where(Addresses.mobile.ilike(_contains(mobile)))
    if birthday is not None:
        stmt = stmt.where(cast(Addresses.birthday, String).ilike(_contains(birthday)))
    if custom is not None:
        stmt = stmt.where(Addresses.custom.ilike(_contains(custom)))
    if notes is not None:
        stmt = stmt.where(Addresses.notes.ilike(_contains(notes)))
    return stmt


def get_addresses_by_filter(
    session: Session,
    name: str | None = None,
    email: str | None = None,
    address: str | None = None,
    phone: str | None = None,
    mobile: str | None = None,
    birthday: str | None = None,
    custom: str | None = None,
    notes: str | None = None,
) -> list[Address]:
    """Retrieve addresses whose fields contain the given values (case-insensitive).

    All provided filters are combined using logical AND. Without any filter
    every address is returned.

    Args:
        session: Active SQLAlchemy session.
        name: Optional name filter.
        email: Optional email filter.
        address: Optional postal address filter.
        phone: Optional phone filter.
        mobile: Optional mobile filter.
        birthday: Optional birthday filter in ISO format.
        custom: Optional custom field filter.
        notes: Optional notes filter.
    Returns:
        A list of matching addresses.
    """
    stmt = _apply_filters(
        select(Addresses),
        name=name,
        email=email,
        address=address,
        phone=phone,
        mobile=mobile,
        birthday=birthday,
        custom=custom,
        notes=notes,
    )
    return [row.to_dataclass() for row in session.scalars(stmt)]


def _has_duplicate_address(session: Session, address: Address, *, exclude_id: int | None = None) -> bool:
    stmt = select(Addresses).where(
        Addresses.name == address.name,
        Addresses.email == address.email,
        Addresses.birthday == address.birthday,
        Addresses.address == address.address,
        Addresses.phone == address.phone,
        Addresses.mobile == address.mobile,
        Addresses.custom == address.custom,
        Addresses.notes == address.notes,
    )
    if exclude_id is not None:
        stmt = stmt.where(Addresses.id != exclude_id)
    return session.scalar(stmt) is not None


def insert_address(session: Session, address: Address) -> Address:
    """Insert a new address entry into the database.

    Args:
        session: Active SQLAlchemy session.
        address: Address data to insert.
    Raises:
        ValueError: If an identical address already exists.
    """
    if _has_duplicate_address(session, address):
        raise ValueError(f"Address '{address.name}' <{address.email}> already exists!")

    row = Addresses(
        name=address.name,
        email=address.email,
        birthday=address.birthday,
        address=address.address,
        phone=address.phone,
        mobile=address.mobile,
        custom=address.custom,
        notes=address.notes,
    )
    session.add(row)
    session.commit()
    return row.to_dataclass()


def delete_address_by_id(session: Session, address_id: int) -> None:
    """Delete an address entry by its unique ID.

    Args:
        session: Active SQLAlchemy session.
        address_id: ID of the address entry to delete.
    """
    session.execute(delete(Addresses).where(Addresses.id == address_id))
    session.commit()


def update_address(session: Session, address_id: int, address: Address) -> Address:
    """Update an existing address entry.

    Args:
        session: Active SQLAlchemy session.
        address_id: ID of the address entry to update.
        address: New address data.
    Raises:
        ValueError: If the address does not exist or would duplicate another row.
    """
    row = session.get(Addresses, address_id)
    if not row:
        raise ValueError("Address not found")
    if _has_duplicate_address(session, address, exclude_id=address_id):
        raise ValueError(f"Address '{address.name}' <{address.email}> already exists!")

    row.name = address.name
    row.email = address.email
    row.birthday = address.birthday
    row.address = address.address
    row.phone = address.phone
    row.mobile = address.mobile
    row.custom = address.custom
    row.notes = address.notes
    session.commit()
    return row.to_dataclass()
