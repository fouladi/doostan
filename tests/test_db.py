"""Tests for doost/db.py."""

from collections.abc import Generator
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from doost import db
from doost.address import Address
from doost.models import Base


@pytest.fixture
def session() -> Generator[Session]:
    engine = create_engine("duckdb:///:memory:")
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(engine, expire_on_commit=False)
    current_session = SessionLocal()
    try:
        yield current_session
    finally:
        current_session.close()
        engine.dispose()


def _insert(
    session: Session,
    name: str,
    email: str,
    *,
    birthday: date | None = None,
    address: str = "",
    phone: str = "",
    mobile: str = "",
    custom: str = "",
    notes: str = "",
) -> Address:
    return db.insert_address(
        session,
        Address(
            id=None,
            name=name,
            email=email,
            birthday=birthday,
            address=address,
            phone=phone,
            mobile=mobile,
            custom=custom,
            notes=notes,
        ),
    )


def test_create_engine_and_session_is_idempotent(tmp_path: Path) -> None:
    db_path = str(tmp_path / "test.db")
    for _ in range(2):
        engine, session_factory = db.create_engine_and_session(db_path)
        with session_factory() as session:
            assert db.get_addresses_by_filter(session) == []
        engine.dispose()


def test_create_engine_and_session_keeps_existing_rows(tmp_path: Path) -> None:
    db_path = str(tmp_path / "test.db")
    engine, session_factory = db.create_engine_and_session(db_path)
    with session_factory() as session:
        _insert(session, "Alice", "alice@example.com")
    engine.dispose()

    engine, session_factory = db.create_engine_and_session(db_path)
    with session_factory() as session:
        assert [item.name for item in db.get_addresses_by_filter(session)] == ["Alice"]
    engine.dispose()


def test_get_addresses_by_filter_without_filters_returns_all(session: Session) -> None:
    _insert(session, "Alice", "alice@example.com")
    _insert(session, "Bob", "bob@example.com")

    results = db.get_addresses_by_filter(session)

    assert sorted(item.name for item in results) == ["Alice", "Bob"]


def test_get_addresses_by_filter_combines_fields(session: Session) -> None:
    _insert(
        session,
        "Alice Adams",
        "alice@example.com",
        birthday=date(1990, 1, 2),
        custom="family",
        address="Main Street 1",
    )
    _insert(session, "Alice Baker", "alice@work.example", custom="work", address="Second Street 2")

    results = db.get_addresses_by_filter(session, name="alice adams")
    assert [item.email for item in results] == ["alice@example.com"]

    results = db.get_addresses_by_filter(session, custom="fam", address="Main")
    assert [item.name for item in results] == ["Alice Adams"]

    results = db.get_addresses_by_filter(session, birthday="1990-01")
    assert [item.name for item in results] == ["Alice Adams"]

    results = db.get_addresses_by_filter(session, name="Alice", custom="family", address="Second")
    assert results == []


def test_insert_address_rejects_identical_duplicates(session: Session) -> None:
    entry = Address(
        id=None,
        name="Alice",
        email="alice@example.com",
        birthday=date(1990, 1, 2),
        address="Main Street 1",
        phone="1000",
        mobile="2000",
        custom="family",
        notes="Prefers email",
    )
    db.insert_address(session, entry)

    with pytest.raises(ValueError, match="already exists"):
        db.insert_address(session, entry)


def test_delete_address_by_id(session: Session) -> None:
    alice = _insert(session, "Alice", "alice@example.com")
    _insert(session, "Bob", "bob@example.com")

    db.delete_address_by_id(session, alice.id or 0)

    assert [item.name for item in db.get_addresses_by_filter(session)] == ["Bob"]


def test_delete_address_by_id_unknown_id_is_safe(session: Session) -> None:
    _insert(session, "Alice", "alice@example.com")

    db.delete_address_by_id(session, 4242)

    assert len(db.get_addresses_by_filter(session)) == 1


def test_update_address_not_found_raises(session: Session) -> None:
    with pytest.raises(ValueError, match="Address not found"):
        db.update_address(
            session,
            9999,
            Address(
                id=None,
                name="X",
                email="x@example.com",
                birthday=None,
                address="",
                phone="",
                mobile="",
                custom="",
                notes="",
            ),
        )


def test_get_addresses_by_filter_phone_mobile_notes(session: Session) -> None:
    _insert(session, "Alice", "alice@example.com", phone="1000", mobile="9000", notes="prefers email")
    _insert(session, "Bob", "bob@example.com", phone="2000", mobile="8000", notes="call after 5pm")

    by_phone = db.get_addresses_by_filter(session, phone="1000")
    assert [item.name for item in by_phone] == ["Alice"]

    by_mobile = db.get_addresses_by_filter(session, mobile="8000")
    assert [item.name for item in by_mobile] == ["Bob"]

    by_notes = db.get_addresses_by_filter(session, notes="EMAIL")
    assert [item.name for item in by_notes] == ["Alice"]


def test_get_addresses_by_filter_email_branch(session: Session) -> None:
    _insert(session, "Alice", "alice@example.com")
    _insert(session, "Bob", "bob@work.example")

    results = db.get_addresses_by_filter(session, email="@example.com")
    assert [item.name for item in results] == ["Alice"]


def test_update_address_rejects_duplicate(session: Session) -> None:
    first = _insert(session, "Alice", "alice@example.com", custom="family")
    second = _insert(session, "Bob", "bob@example.com", custom="work")

    # Updating Bob to be identical to Alice must be rejected.
    duplicate = Address(
        id=None,
        name=first.name,
        email=first.email,
        birthday=first.birthday,
        address=first.address,
        phone=first.phone,
        mobile=first.mobile,
        custom=first.custom,
        notes=first.notes,
    )
    with pytest.raises(ValueError, match="already exists"):
        db.update_address(session, second.id or 0, duplicate)


def test_update_address_succeeds(session: Session) -> None:
    entry = _insert(session, "Alice", "alice@example.com", custom="family")
    updated = db.update_address(
        session,
        entry.id or 0,
        Address(
            id=None,
            name="Alice Updated",
            email="alice@example.com",
            birthday=date(1991, 5, 6),
            address="New Street",
            phone="555",
            mobile="666",
            custom="friend",
            notes="changed",
        ),
    )
    assert updated.name == "Alice Updated"
    assert updated.birthday == date(1991, 5, 6)
