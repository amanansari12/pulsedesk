from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.user import UserCreate, UserResponse, UserUpdate

# ---------------------------------------------------------
# UserCreate Tests
# ---------------------------------------------------------


def test_user_create_with_valid_data():
    """A user should be created with valid registration data."""

    user = UserCreate(
        email="aman@example.com",
        password="password123",
        full_name="Aman Ansari",
    )

    assert user.email == "aman@example.com"
    assert user.password == "password123"
    assert user.full_name == "Aman Ansari"


def test_user_create_rejects_invalid_email():
    """Registration should reject an invalid email address."""

    with pytest.raises(ValidationError):
        UserCreate(
            email="invalid-email",
            password="password123",
            full_name="Aman Ansari",
        )


@pytest.mark.parametrize(
    "password",
    [
        "",
        "1234567",
        "a" * 129,
    ],
)
def test_user_create_rejects_invalid_password_length(password):
    """Password must contain between 8 and 128 characters."""

    with pytest.raises(ValidationError):
        UserCreate(
            email="aman@example.com",
            password=password,
            full_name="Aman Ansari",
        )


@pytest.mark.parametrize(
    "password",
    [
        "12345678",
        "a" * 128,
    ],
)
def test_user_create_accepts_password_boundary_lengths(password):
    """Password should accept its minimum and maximum lengths."""

    user = UserCreate(
        email="aman@example.com",
        password=password,
        full_name="Aman Ansari",
    )

    assert user.password == password


@pytest.mark.parametrize(
    "full_name",
    [
        "",
        "a" * 256,
    ],
)
def test_user_create_rejects_invalid_full_name_length(full_name):
    """Full name must contain between 1 and 255 characters."""

    with pytest.raises(ValidationError):
        UserCreate(
            email="aman@example.com",
            password="password123",
            full_name=full_name,
        )


def test_user_create_rejects_missing_required_fields():
    """Registration should require all three fields."""

    with pytest.raises(ValidationError):
        UserCreate.model_validate(
            {
                "email": "aman@example.com",
            }
        )


# ---------------------------------------------------------
# UserUpdate Tests
# ---------------------------------------------------------


def test_user_update_with_email_only():
    """A user should be able to update only their email."""

    update = UserUpdate(email="newemail@example.com")

    assert update.email == "newemail@example.com"

    # Only explicitly provided fields should be included.
    assert update.model_dump(exclude_unset=True) == {"email": "newemail@example.com"}


def test_user_update_with_full_name_only():
    """A user should be able to update only their full name."""

    update = UserUpdate(full_name="New Name")

    assert update.full_name == "New Name"

    # Unspecified fields must not appear in the update payload.
    assert update.model_dump(exclude_unset=True) == {"full_name": "New Name"}


def test_user_update_with_both_fields():
    """A user should be able to update email and full name together."""

    update = UserUpdate(
        email="newemail@example.com",
        full_name="New Name",
    )

    assert update.model_dump(exclude_unset=True) == {
        "email": "newemail@example.com",
        "full_name": "New Name",
    }


def test_user_update_with_no_fields():
    """An empty update should produce an empty update dictionary."""

    update = UserUpdate()

    # No fields were explicitly provided by the client.
    assert update.model_fields_set == set()

    assert update.model_dump(exclude_unset=True) == {}


def test_user_update_rejects_invalid_email():
    """An invalid email should be rejected during profile updates."""

    with pytest.raises(ValidationError):
        UserUpdate(email="invalid-email")


@pytest.mark.parametrize(
    "full_name",
    [
        "",
        "a" * 256,
    ],
)
def test_user_update_rejects_invalid_full_name(full_name):
    """Updated full name must satisfy the minimum and maximum length constraints."""

    with pytest.raises(ValidationError):
        UserUpdate(full_name=full_name)


@pytest.mark.parametrize(
    "payload",
    [
        {"email": None},
        {"full_name": None},
    ],
)
def test_user_update_rejects_explicit_none(payload):
    """Non-nullable profile fields must reject explicitly supplied null values."""

    # Explicit null must not be confused with an omitted field.
    with pytest.raises(ValidationError):
        UserUpdate(**payload)


def test_user_update_rejects_none_for_both_fields():
    """Both profile fields must reject explicit null values in the same request."""

    with pytest.raises(ValidationError):
        UserUpdate(
            email=None,
            full_name=None,
        )


def test_user_update_preserves_explicitly_provided_fields():
    """The schema should distinguish supplied fields from omitted fields."""

    update = UserUpdate(email="newemail@example.com")

    # email was provided, but full_name was omitted.
    assert update.model_fields_set == {"email"}

    # PATCH payload should contain only the provided email.
    assert update.model_dump(exclude_unset=True) == {"email": "newemail@example.com"}


# ---------------------------------------------------------
# UserResponse Tests
# ---------------------------------------------------------


@pytest.fixture
def user_orm_object():
    """
    Create a SQLAlchemy-like object for response schema testing.

    SimpleNamespace provides attributes without requiring
    an actual database connection.
    """

    return SimpleNamespace(
        id=uuid4(),
        email="aman@example.com",
        full_name="Aman Ansari",
        is_active=True,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
        password_hash="sensitive_password_hash",
    )


def test_user_response_from_orm_attributes(user_orm_object):
    """UserResponse should validate an object using its attributes."""

    response = UserResponse.model_validate(user_orm_object)

    assert response.id == user_orm_object.id
    assert response.email == user_orm_object.email
    assert response.full_name == user_orm_object.full_name
    assert response.is_active is True


def test_user_response_contains_correct_datetime_fields(user_orm_object):
    """Response should preserve the ORM datetime values."""

    response = UserResponse.model_validate(user_orm_object)

    assert response.created_at == user_orm_object.created_at
    assert response.updated_at == user_orm_object.updated_at


def test_user_response_does_not_expose_password_hash(user_orm_object):
    """Sensitive password hash must not appear in API response."""

    response = UserResponse.model_validate(user_orm_object)

    response_data = response.model_dump()

    assert "password_hash" not in response_data
    assert "password_hash" not in response.model_dump_json()


def test_user_response_rejects_invalid_email(user_orm_object):
    """Response should reject invalid email data from the ORM object."""

    user_orm_object.email = "invalid-email"

    with pytest.raises(ValidationError):
        UserResponse.model_validate(user_orm_object)


def test_user_response_rejects_missing_required_attribute():
    """Response should fail when a required attribute is missing."""

    incomplete_user = SimpleNamespace(
        id=uuid4(),
        email="aman@example.com",
    )

    with pytest.raises(ValidationError):
        UserResponse.model_validate(incomplete_user)


def test_user_response_serializes_to_json(user_orm_object):
    """Response should be serializable into JSON."""

    response = UserResponse.model_validate(user_orm_object)

    json_data = response.model_dump(mode="json")

    assert isinstance(json_data["id"], str)
    assert isinstance(json_data["created_at"], str)
    assert isinstance(json_data["updated_at"], str)
