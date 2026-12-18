from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from hashlib import sha256
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from psycopg import Error
from sqlalchemy import Connection, Engine, create_engine, inspect, text
from sqlalchemy.exc import DBAPIError

REVISION = "6e67ada5fa7e"
PREVIOUS = "d4e8a2c6f1b3"

_TEMPLATE = """
    INSERT INTO waiver_templates (id, tenant_id, popup_id, title, draft_content)
    VALUES (:template, :tenant, :popup, 'Test waiver', '{}')
"""
_VERSION = """
    INSERT INTO waiver_template_versions
      (id, tenant_id, popup_id, template_id, version_number, content, content_sha256,
       published_by, published_at, publication_hmac, publication_key_id)
    VALUES (:version, :tenant, :popup, :template, 1, '{}', repeat('a', 64), :staff, now(),
            repeat('e', 64), 'test-key')
"""
_SIGNATURE = """
    INSERT INTO waiver_signatures
      (id, tenant_id, popup_id, version_id, content_sha256, source,
       signer_human_id, signer_user_id, signer_legal_name, esign_consent_at,
       acknowledgments, signature_kind, signature_data, signature_sha256,
       record_digest, record_hmac, hmac_key_id, submission_sha256, sealed_attendee_ids,
       membership_hmac)
    VALUES (:signature, :tenant, :popup, :version, repeat('a', 64), 'kiosk',
            :human, :staff, 'Test signer', now(), '{}', 'typed', 'Test signer',
            repeat('e', 64), repeat('b', 64), repeat('c', 64), 'test-key', :submission,
            ARRAY[CAST(:attendee AS uuid)], repeat('d', 64))
"""
_PARTICIPANT = """
    INSERT INTO waiver_signature_participants
      (id, tenant_id, popup_id, signature_id, attendee_id, role, legal_name,
       date_of_birth, age_at_signing)
    VALUES (:participant, :tenant, :popup, :signature, :attendee, 'self',
            'Test signer', DATE '1990-01-01', 36)
"""
_LEGACY = """
    INSERT INTO waiver_legacy_records
      (id, tenant_id, popup_id, source_waiver_id, participant_key, source_data, matched_attendee_id)
    VALUES (:legacy, :tenant, :popup, 'test-waiver', repeat('a', 64), '{}', :attendee)
"""
_RAW_LEGACY = """
    INSERT INTO waiver_legacy_records
      (id, tenant_id, popup_id, source_waiver_id, participant_key, source_data, proposals)
    VALUES (:legacy, :tenant, :popup, 'test-waiver', :participant_key, '{}', '[]')
"""
_KIOSK_SESSION = """
    INSERT INTO waiver_kiosk_sessions
      (id, tenant_id, popup_id, issuer_user_id, token_digest, pin_salt, pin_digest,
       expires_at, failed_pin_attempts, lookup_count)
    VALUES (:session, :tenant, :popup, :staff, repeat('1', 64), repeat('2', 32),
            repeat('3', 64), now() + interval '1 hour', 0, 0)
"""
_KIOSK_GRANT = """
    INSERT INTO waiver_kiosk_grants
      (id, tenant_id, popup_id, session_id, attendee_id, version_id, content_sha256,
       token_digest, expires_at)
    VALUES (:grant, :tenant, :popup, :session, :attendee, :version, repeat('a', 64),
            repeat('4', 64), now() + interval '1 hour')
"""
_AUDIT = """
    INSERT INTO waiver_audit_events
      (id, tenant_id, popup_id, entity_type, entity_id, event, actor_user_id, event_metadata)
    VALUES (:audit, :tenant, :popup, 'attendee', :attendee, 'reminded', :staff, '{}')
"""


def _config(connection: Connection) -> Config:
    config = Config("alembic.ini")
    config.attributes["connection"] = connection
    return config


@pytest.fixture(scope="module")
def waiver_migration_engine(test_engine: Engine) -> Iterator[Engine]:
    # The new revision hasn't shipped yet. Exercise its transitions in an empty
    # database on this worker's existing Postgres, not against the suite's data.
    database = f"waiver_migration_{uuid4().hex}"
    engine = create_engine(test_engine.url.set(database=database))
    with test_engine.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as admin:
        admin.exec_driver_sql(f"CREATE DATABASE {database} TEMPLATE template0")
        try:
            with engine.begin() as connection:
                command.upgrade(_config(connection), PREVIOUS)
            yield engine
        finally:
            engine.dispose()
            admin.exec_driver_sql(f"DROP DATABASE {database}")


@contextmanager
def _expect_error(
    connection: Connection,
    sqlstate: str,
    *,
    constraint: str | None = None,
    match: str | None = None,
) -> Iterator[None]:
    with pytest.raises(DBAPIError, match=match) as error, connection.begin_nested():
        yield
    original = error.value.orig
    assert isinstance(original, Error)
    assert original.sqlstate == sqlstate
    if constraint is not None:
        assert original.diag.constraint_name == constraint


def _assert_downgrade_refused(connection: Connection, message: str) -> None:
    with _expect_error(connection, "P0001", match=message):
        command.downgrade(_config(connection), PREVIOUS)
    assert (
        connection.exec_driver_sql(
            "SELECT version_num FROM alembic_version"
        ).scalar_one()
        == REVISION
    )


def _seed_tenant_popup(connection: Connection) -> tuple[UUID, UUID]:
    tenant, popup = uuid4(), uuid4()
    connection.execute(
        text("INSERT INTO tenants (id, name, slug) VALUES (:tenant, 'Waivers', :slug)"),
        {"tenant": tenant, "slug": f"waivers-{tenant}"},
    )
    connection.execute(
        text(
            "INSERT INTO popups (id, tenant_id, name, slug, status) "
            "VALUES (:popup, :tenant, 'Waivers', :slug, 'draft')"
        ),
        {"tenant": tenant, "popup": popup, "slug": f"waivers-{popup}"},
    )
    return tenant, popup


def _seed_waiver_subject(
    connection: Connection, tenant: UUID, popup: UUID
) -> dict[str, UUID | str | None]:
    data: dict[str, UUID | str | None] = {
        key: uuid4()
        for key in (
            "staff",
            "attendee",
            "template",
            "version",
            "session",
            "grant",
            "legacy",
            "signature",
            "participant",
        )
    }
    data.update(tenant=tenant, popup=popup, human=None, submission="f" * 64)
    connection.execute(
        text("""
            INSERT INTO users (id, tenant_id, email, role, deleted, auth_attempts)
            VALUES (:staff, :tenant, 'waiver-reviewer@example.com', 'ADMIN', false, 0)
        """),
        data,
    )
    connection.execute(
        text("""
            INSERT INTO attendees (id, tenant_id, popup_id, name)
            VALUES (:attendee, :tenant, :popup, 'Test signer')
        """),
        data,
    )
    for insert in (_TEMPLATE, _VERSION):
        connection.execute(text(insert), data)
    return data


def test_waiver_upgrade_from_upstream(waiver_migration_engine: Engine) -> None:
    with waiver_migration_engine.connect() as connection, connection.begin() as tx:
        config = _config(connection)
        tenant, popup = _seed_tenant_popup(connection)
        data = {"old": uuid4(), "invalid": uuid4(), "tenant": tenant, "popup": popup}
        connection.execute(
            text("""
                INSERT INTO attendees (id, tenant_id, popup_id, name, additional_data)
                VALUES (:old, :tenant, :popup, 'Pre-waiver attendee', '{"date_of_birth":"1990-01-01"}'),
                       (:invalid, :tenant, :popup, 'Invalid DOB', '{"date_of_birth":"2024-02-31"}')
            """),
            data,
        )
        command.upgrade(config, REVISION)
        inspector = inspect(connection)
        required = {
            "waiver_template_versions": {"publication_hmac", "publication_key_id"},
            "waiver_signatures": {
                "sealed_attendee_ids",
                "membership_hmac",
                "mark_storage_sha256",
                "submission_sha256",
                "proof_revision",
            },
            "waiver_signature_participants": {"proof_revision"},
            "waiver_legacy_records": {"approval_revision"},
        }
        for table, names in required.items():
            columns = {c["name"]: c["nullable"] for c in inspector.get_columns(table)}
            assert all(columns[name] is False for name in names)
        indexes = dict(
            connection.exec_driver_sql("""
                SELECT indexname, indexdef FROM pg_indexes
                WHERE schemaname = 'public'
                  AND tablename IN ('waiver_signatures', 'waiver_template_versions')
            """).all()
        )
        assert "USING gin (sealed_attendee_ids)" in indexes["ix_waiver_sealed_members"]
        assert "WHERE (void_hmac IS NULL)" in indexes["uq_waiver_submission"]
        assert " WHERE " not in indexes["uq_waiver_version_number"]
        snapshots = connection.execute(
            text("""
                SELECT id, waiver_authority_dob FROM attendees
                WHERE id IN (:old, :invalid)
            """),
            data,
        )
        assert dict(snapshots.all()) == {
            data["old"]: date(1990, 1, 1),
            data["invalid"]: None,
        }
        assert (
            connection.execute(
                text("SELECT waivers_enabled FROM popups WHERE id = :popup"),
                {"popup": popup},
            ).scalar_one()
            is False
        )

        for template_type in ("waiver_signed", "waiver_reminder", "login_code_human"):
            connection.execute(
                text("""
                    INSERT INTO email_templates
                      (id, tenant_id, template_type, html_content, is_active)
                    VALUES (:id, :tenant, :kind, '<p>Test template</p>', true)
                """),
                {"id": uuid4(), "tenant": tenant, "kind": template_type},
            )
        with _expect_error(connection, "23514", constraint="ck_email_templates_scope"):
            connection.execute(
                text("""
                    UPDATE email_templates SET popup_id = :popup
                    WHERE tenant_id = :tenant AND template_type = 'waiver_signed'
                """),
                {"popup": popup, "tenant": tenant},
            )
        _assert_downgrade_refused(
            connection, "native waivers: waiver email overrides exist"
        )
        tx.rollback()


def test_waiver_clean_downgrade(waiver_migration_engine: Engine) -> None:
    with waiver_migration_engine.connect() as connection, connection.begin() as tx:
        config = _config(connection)
        command.upgrade(config, REVISION)
        tenant, popup = _seed_tenant_popup(connection)
        email = uuid4()
        attendee = uuid4()
        data = {"email": email, "attendee": attendee, "tenant": tenant, "popup": popup}
        connection.execute(
            text("""
                INSERT INTO email_templates (id, tenant_id, template_type, html_content, is_active)
                VALUES (:email, :tenant, 'login_code_human', '<p>Login</p>', true)
            """),
            data,
        )
        connection.execute(
            text("""
                INSERT INTO attendees (id, tenant_id, popup_id, name, additional_data)
                VALUES (:attendee, :tenant, :popup, 'Test attendee', '{"date_of_birth":"1990-01-01"}')
            """),
            data,
        )
        command.downgrade(config, PREVIOUS)
        revision = connection.exec_driver_sql(
            "SELECT version_num FROM alembic_version"
        ).scalar_one()
        assert revision == PREVIOUS
        assert connection.execute(
            text("SELECT additional_data FROM attendees WHERE id = :attendee"), data
        ).scalar_one() == {"date_of_birth": "1990-01-01"}
        assert (
            connection.execute(
                text("SELECT template_type FROM email_templates WHERE id = :email"),
                data,
            ).scalar_one()
            == "login_code_human"
        )
        with _expect_error(connection, "23514", constraint="ck_email_templates_scope"):
            connection.execute(
                text(
                    "UPDATE email_templates SET template_type = 'waiver_signed' WHERE id = :email"
                ),
                data,
            )
        tx.rollback()


def test_waiver_scope_and_permissions(test_engine: Engine) -> None:
    ids = {
        key: uuid4()
        for key in (
            "other_tenant",
            "other_popup",
            "sibling_popup",
            "template",
            "draft",
            "other_template",
            "version",
            "signature",
            "participant",
            "legacy",
            "audit",
            "human",
            "foreign_human",
            "staff",
            "foreign_staff",
            "superadmin",
            "attendee",
            "sibling_attendee",
        )
    }
    with test_engine.connect() as connection, connection.begin() as tx:
        tenant, popup = _seed_tenant_popup(connection)
        data = {**ids, "tenant": tenant, "popup": popup, "submission": "f" * 64}
        connection.execute(
            text(
                "INSERT INTO tenants (id, name, slug) VALUES (:other_tenant, 'Other', :slug)"
            ),
            {**data, "slug": f"waiver-tenant-{ids['other_tenant']}"},
        )
        connection.execute(
            text("""
                INSERT INTO popups (id, tenant_id, name, slug, status) VALUES
                  (:other_popup, :other_tenant, 'Other', :other_slug, 'draft'),
                  (:sibling_popup, :tenant, 'Sibling', :sibling_slug, 'draft')
            """),
            {
                **data,
                "other_slug": str(ids["other_popup"]),
                "sibling_slug": str(ids["sibling_popup"]),
            },
        )
        connection.execute(
            text("""
                INSERT INTO users (id, tenant_id, email, role, deleted, auth_attempts) VALUES
                  (:staff, :tenant, 'waiver-admin@example.com', 'ADMIN', false, 0),
                  (:foreign_staff, :other_tenant, 'waiver-foreign@example.com', 'ADMIN', false, 0),
                  (:superadmin, NULL, 'waiver-super@example.com', 'SUPERADMIN', false, 0)
            """),
            data,
        )
        connection.execute(
            text("""
                INSERT INTO humans (id, tenant_id, email) VALUES
                  (:human, :tenant, 'waiver-human@example.com'),
                  (:foreign_human, :other_tenant, 'waiver-foreign-human@example.com')
            """),
            data,
        )
        connection.execute(
            text("""
                INSERT INTO attendees (id, tenant_id, popup_id, name) VALUES
                  (:attendee, :tenant, :popup, 'Test signer'),
                  (:sibling_attendee, :tenant, :sibling_popup, 'Sibling attendee')
            """),
            data,
        )
        connection.execute(
            text(_TEMPLATE),
            {
                **data,
                "tenant": ids["other_tenant"],
                "popup": ids["other_popup"],
                "template": ids["other_template"],
            },
        )

        connection.exec_driver_sql("SET LOCAL ROLE tenant_role")
        connection.execute(
            text("SELECT set_config('app.tenant_id', :tenant, true)"),
            {"tenant": str(tenant)},
        )
        with _expect_error(connection, "42501"):
            connection.execute(text(_TEMPLATE), data)
        with _expect_error(connection, "42501", match="permission denied"):
            connection.execute(
                text(_RAW_LEGACY),
                {
                    **data,
                    "tenant": ids["other_tenant"],
                    "popup": ids["other_popup"],
                    "participant_key": "raw",
                },
            )
        connection.exec_driver_sql("RESET ROLE")
        with _expect_error(connection, "23503", constraint="fk_waiver_template_popup"):
            connection.execute(text(_TEMPLATE), {**data, "popup": ids["other_popup"]})
        connection.execute(text(_TEMPLATE), data)
        with _expect_error(connection, "23505", constraint="uq_waiver_template_popup"):
            connection.execute(text(_TEMPLATE), {**data, "template": uuid4()})
        connection.execute(
            text(_TEMPLATE),
            {**data, "popup": ids["sibling_popup"], "template": ids["draft"]},
        )
        connection.exec_driver_sql("SET LOCAL ROLE tenant_role")
        assert set(
            connection.exec_driver_sql("SELECT id FROM waiver_templates").scalars()
        ) == {ids["template"], ids["draft"]}
        with _expect_error(connection, "42501"):
            connection.execute(text(_VERSION), data)
        with _expect_error(connection, "42501"):
            connection.execute(text(_SIGNATURE), data)
        with _expect_error(connection, "42501"):
            connection.execute(text(_PARTICIPANT), data)
        connection.exec_driver_sql("RESET ROLE")

        with _expect_error(
            connection, "23503", constraint="fk_waiver_version_template"
        ):
            connection.execute(text(_VERSION), {**data, "popup": ids["sibling_popup"]})
        with _expect_error(connection, "23503", constraint="waiver_staff_actor_scope"):
            connection.execute(text(_VERSION), {**data, "staff": ids["foreign_staff"]})
        connection.execute(text(_VERSION), {**data, "staff": ids["superadmin"]})
        with _expect_error(connection, "23505", constraint="uq_waiver_version_number"):
            connection.execute(text(_VERSION), {**data, "version": uuid4()})
        delete_template = text("DELETE FROM waiver_templates WHERE id = :template")
        with _expect_error(
            connection, "23503", constraint="fk_waiver_version_template"
        ):
            connection.execute(delete_template, data)
        assert (
            connection.execute(
                delete_template, {**data, "template": ids["draft"]}
            ).rowcount
            == 1
        )

        with _expect_error(
            connection, "23503", constraint="fk_waiver_signature_version"
        ):
            connection.execute(
                text(_SIGNATURE), {**data, "popup": ids["sibling_popup"]}
            )
        with _expect_error(connection, "23503", constraint="fk_waiver_signature_human"):
            connection.execute(
                text(_SIGNATURE), {**data, "human": ids["foreign_human"]}
            )
        with _expect_error(connection, "23503", constraint="waiver_staff_actor_scope"):
            connection.execute(
                text(_SIGNATURE), {**data, "staff": ids["foreign_staff"]}
            )
        connection.execute(text(_SIGNATURE), data)
        with _expect_error(
            connection, "23503", constraint="fk_waiver_participant_attendee"
        ):
            connection.execute(
                text(_PARTICIPANT), {**data, "attendee": ids["sibling_attendee"]}
            )
        with _expect_error(
            connection, "23503", constraint="fk_waiver_participant_signature"
        ):
            connection.execute(
                text(_PARTICIPANT),
                {
                    **data,
                    "popup": ids["sibling_popup"],
                    "attendee": ids["sibling_attendee"],
                },
            )
        connection.execute(text(_PARTICIPANT), data)
        with _expect_error(connection, "23503", constraint="fk_waiver_legacy_attendee"):
            connection.execute(
                text(_LEGACY), {**data, "attendee": ids["sibling_attendee"]}
            )
        connection.execute(text(_LEGACY), data)
        raw = {**data, "legacy": uuid4(), "participant_key": "raw"}
        approval_revision = connection.execute(
            text(_RAW_LEGACY + " RETURNING approval_revision"), raw
        ).scalar_one()
        assert isinstance(approval_revision, UUID)
        assert connection.execute(
            text("""
                SELECT status, matched_attendee_id, coverage_hmac, archive_hmac
                FROM waiver_legacy_records WHERE id = :legacy
            """),
            raw,
        ).one() == ("legacy", None, None, None)
        with _expect_error(
            connection, "23505", constraint="uq_waiver_legacy_source_participant"
        ):
            connection.execute(text(_RAW_LEGACY), {**raw, "legacy": uuid4()})
        connection.exec_driver_sql("SET LOCAL ROLE tenant_role")
        for statement in (_LEGACY, _RAW_LEGACY):
            with _expect_error(connection, "42501"):
                connection.execute(text(statement), {**raw, "legacy": uuid4()})
        with _expect_error(connection, "23503", constraint="waiver_staff_actor_scope"):
            connection.execute(text(_AUDIT), {**data, "staff": ids["foreign_staff"]})
        connection.execute(text(_AUDIT), data)

        for table, column in (
            ("waiver_templates", "draft_content"),
            ("waiver_template_versions", "content"),
            ("waiver_signatures", "signature_data"),
            ("waiver_signatures", "pdf_archive_hmac"),
            ("waiver_signatures", "voided_at"),
            ("waiver_signature_participants", "legal_name"),
            ("waiver_legacy_records", "source_data"),
            ("waiver_audit_events", "event_metadata"),
        ):
            with _expect_error(connection, "42501"):
                connection.exec_driver_sql(f"UPDATE {table} SET {column} = {column}")
            with _expect_error(connection, "42501"):
                connection.exec_driver_sql(f"DELETE FROM {table}")
        with _expect_error(connection, "42501"):
            connection.exec_driver_sql("SELECT id FROM waiver_signatures FOR UPDATE")
        for table in ("waiver_kiosk_sessions", "waiver_kiosk_grants"):
            with _expect_error(connection, "42501"):
                connection.exec_driver_sql(f"SELECT id FROM {table}")

        connection.exec_driver_sql("SET LOCAL ROLE tenant_viewer_role")
        for table, private_column in (
            ("waiver_signatures", "signature_data"),
            ("waiver_signatures", "membership_hmac"),
            ("waiver_signatures", "proof_revision"),
            ("waiver_signature_participants", "legal_name"),
            ("waiver_legacy_records", "source_data"),
            ("waiver_legacy_records", "proposals"),
            ("waiver_legacy_records", "coverage_hmac"),
            ("waiver_legacy_records", "coverage_hmac_key_id"),
            ("waiver_legacy_records", "coverage_approver_user_id"),
            ("waiver_legacy_records", "coverage_resign_cutoff"),
            ("waiver_legacy_records", "approval_revision"),
            ("waiver_audit_events", "event_metadata"),
        ):
            with _expect_error(connection, "42501"):
                connection.exec_driver_sql(f"SELECT {private_column} FROM {table}")
        attendee_id = (
            connection.exec_driver_sql("""
            SELECT p.attendee_id, v.requires_resign, s.voided_at, a.created_at
            FROM waiver_signatures s
            JOIN waiver_signature_participants p
              ON (p.tenant_id, p.popup_id, p.signature_id) = (s.tenant_id, s.popup_id, s.id)
            JOIN waiver_template_versions v
              ON (v.tenant_id, v.popup_id, v.id) = (s.tenant_id, s.popup_id, s.version_id)
            JOIN waiver_audit_events a
              ON (a.tenant_id, a.popup_id, a.entity_id) = (p.tenant_id, p.popup_id, p.attendee_id)
            WHERE a.entity_type = 'attendee' AND a.event = 'reminded'
        """)
            .one()
            .attendee_id
        )
        assert attendee_id == ids["attendee"]
        assert (
            connection.exec_driver_sql(
                "SELECT matched_attendee_id FROM waiver_legacy_records "
                "WHERE matched_attendee_id IS NOT NULL"
            ).scalar_one()
            == ids["attendee"]
        )
        connection.execute(
            text("SELECT set_config('app.tenant_id', :tenant, true)"),
            {"tenant": str(ids["other_tenant"])},
        )
        assert (
            connection.exec_driver_sql("SELECT id FROM waiver_templates").scalar_one()
            == ids["other_template"]
        )
        for table in (
            "waiver_template_versions",
            "waiver_signatures",
            "waiver_signature_participants",
            "waiver_legacy_records",
            "waiver_audit_events",
        ):
            assert (
                connection.exec_driver_sql(
                    f"SELECT count(tenant_id) FROM {table}"
                ).scalar_one()
                == 0
            )
        tx.rollback()


@pytest.mark.parametrize("state", ["enabled popup", "legacy import", "kiosk session"])
def test_waiver_downgrade_refuses_occupied_state(
    waiver_migration_engine: Engine, state: str
) -> None:
    with waiver_migration_engine.connect() as connection, connection.begin() as tx:
        command.upgrade(_config(connection), REVISION)
        tenant, popup = _seed_tenant_popup(connection)
        data = {"tenant": tenant, "popup": popup}
        if state == "enabled popup":
            connection.execute(
                text("UPDATE popups SET waivers_enabled = true WHERE id = :popup"), data
            )
            message = "native waivers: popups have waivers enabled"
        elif state == "legacy import":
            connection.execute(
                text(_RAW_LEGACY),
                {**data, "legacy": uuid4(), "participant_key": "raw"},
            )
            message = "native waivers: waiver records exist"
        else:
            kiosk = {**data, "session": uuid4(), "staff": uuid4()}
            connection.execute(
                text("""
                    INSERT INTO users (id, tenant_id, email, role, deleted, auth_attempts)
                    VALUES (:staff, :tenant, 'kiosk-issuer@example.com', 'ADMIN', false, 0)
                """),
                kiosk,
            )
            # Deliberately no other waiver records, including kiosk grants.
            connection.execute(text(_KIOSK_SESSION), kiosk)
            message = "native waivers: waiver records exist"
        _assert_downgrade_refused(connection, message)
        tx.rollback()


@pytest.mark.parametrize(
    ("initial_dob", "changed_dob", "frozen"),
    [(None, "1990-01-01", None), ("1990-01-01", "1991-01-01", date(1990, 1, 1))],
)
def test_dob_remains_frozen_and_downgrade_refuses_snapshot_changes(
    waiver_migration_engine: Engine,
    initial_dob: str | None,
    changed_dob: str,
    frozen: date | None,
) -> None:
    with waiver_migration_engine.connect() as connection, connection.begin() as tx:
        command.upgrade(_config(connection), REVISION)
        tenant, popup = _seed_tenant_popup(connection)
        data = {"id": uuid4(), "tenant": tenant, "popup": popup}
        inserted = connection.execute(
            text("""
                INSERT INTO attendees
                    (id, tenant_id, popup_id, name, additional_data, waiver_authority_dob)
                VALUES (:id, :tenant, :popup, 'Test attendee',
                        jsonb_build_object('date_of_birth', CAST(:dob AS text)), DATE '2000-01-01')
                RETURNING waiver_authority_dob
            """),
            {**data, "dob": initial_dob},
        ).scalar_one()
        assert inserted == frozen
        connection.exec_driver_sql("SET LOCAL ROLE tenant_role")
        connection.execute(
            text("SELECT set_config('app.tenant_id', :tenant, true)"),
            {"tenant": str(tenant)},
        )
        updated = connection.execute(
            text("""
                UPDATE attendees
                SET additional_data = jsonb_build_object('date_of_birth', CAST(:dob AS text)),
                    waiver_authority_dob = DATE '2000-01-01'
                WHERE id = :id RETURNING waiver_authority_dob
            """),
            {**data, "dob": changed_dob},
        ).scalar_one()
        assert updated == frozen
        connection.exec_driver_sql("RESET ROLE")
        _assert_downgrade_refused(
            connection, "re-upgrading would change frozen attendee dates of birth"
        )
        tx.rollback()


def test_kiosk_scope_privacy_and_dob_attempt_cap(test_engine: Engine) -> None:
    with test_engine.connect() as connection, connection.begin() as tx:
        data = _seed_waiver_subject(connection, *_seed_tenant_popup(connection))
        connection.exec_driver_sql("SET LOCAL ROLE tenant_role")
        with _expect_error(connection, "42501"):
            connection.execute(text(_KIOSK_SESSION), data)
        with _expect_error(connection, "42501"):
            connection.execute(text(_KIOSK_GRANT), data)
        connection.exec_driver_sql("RESET ROLE")
        connection.execute(text(_KIOSK_SESSION), data)
        with _expect_error(
            connection, "23503", constraint="fk_waiver_kiosk_grant_attendee"
        ):
            connection.execute(text(_KIOSK_GRANT), {**data, "attendee": uuid4()})
        assert (
            connection.execute(
                text(_KIOSK_GRANT + " RETURNING failed_dob_attempts"), data
            ).scalar_one()
            == 0
        )
        update_attempts = text("""
            UPDATE waiver_kiosk_grants SET failed_dob_attempts = :attempts WHERE id = :grant
            RETURNING failed_dob_attempts
        """)
        for attempts in (-1, 4):
            with _expect_error(
                connection,
                "23514",
                constraint="ck_waiver_kiosk_grant_failed_dob_attempts",
            ):
                connection.execute(update_attempts, {**data, "attempts": attempts})
        assert (
            connection.execute(update_attempts, {**data, "attempts": 3}).scalar_one()
            == 3
        )
        tx.rollback()


def test_sealed_archive_and_void_are_final(test_engine: Engine) -> None:
    with test_engine.connect() as connection, connection.begin() as tx:
        data = _seed_waiver_subject(connection, *_seed_tenant_popup(connection))
        connection.execute(text(_SIGNATURE), data)
        duplicate = {**data, "signature": uuid4()}
        with _expect_error(connection, "23505", constraint="uq_waiver_submission"):
            connection.execute(text(_SIGNATURE), duplicate)
        with _expect_error(
            connection, "23514", match="Missing waiver archive metadata"
        ):
            connection.execute(
                text("""
                    UPDATE waiver_signatures SET pdf_archive_hmac = repeat('a', 64)
                    WHERE id = :signature
                """),
                data,
            )
        connection.execute(
            text("""
                UPDATE waiver_signatures
                SET pdf_archive_hmac = repeat('a', 64), pdf_sha256 = repeat('b', 64),
                    pdf_object_key = 'synthetic.pdf', voided_at = now()
                WHERE id = :signature
            """),
            data,
        )
        # An unauthenticated void timestamp does not release the submission.
        with _expect_error(connection, "23505", constraint="uq_waiver_submission"):
            connection.execute(text(_SIGNATURE), duplicate)
        connection.execute(
            text("""
                UPDATE waiver_signatures
                SET void_hmac = repeat('c', 64), void_key_id = 'test-key',
                    void_actor_user_id = :staff, void_reason = 'Synthetic void'
                WHERE id = :signature
            """),
            data,
        )
        for change, message in (
            ("pdf_object_key = 'other.pdf'", "Waiver archive is immutable"),
            ("pdf_archive_hmac = NULL", "Waiver archive is immutable"),
            ("void_hmac = NULL", "Sealed waiver void is immutable"),
            ("void_reason = 'Different reason'", "Sealed waiver void is immutable"),
        ):
            with _expect_error(connection, "23514", match=message):
                connection.execute(
                    text(
                        f"UPDATE waiver_signatures SET {change} WHERE id = :signature"
                    ),
                    data,
                )
        connection.execute(text(_SIGNATURE), duplicate)
        tx.rollback()


def test_proof_writes_hash_exact_marks_and_replace_revisions(
    test_engine: Engine,
) -> None:
    with test_engine.connect() as connection, connection.begin() as tx:
        data = _seed_waiver_subject(connection, *_seed_tenant_popup(connection))
        assert (
            connection.execute(
                text(_SIGNATURE + " RETURNING mark_storage_sha256"), data
            ).scalar_one()
            == sha256(b"Test signer").hexdigest()
        )
        assert (
            connection.execute(
                text(_PARTICIPANT + " RETURNING mark_storage_sha256"), data
            ).scalar_one()
            is None
        )
        assert (
            connection.execute(
                text("""
                UPDATE waiver_signature_participants
                SET child_signature_data = 'Exact child mark ', mark_storage_sha256 = 'ignored'
                WHERE id = :participant RETURNING mark_storage_sha256
            """),
                data,
            ).scalar_one()
            == sha256(b"Exact child mark ").hexdigest()
        )
        connection.execute(text(_LEGACY), data)
        for table, key, revision, value in (
            ("waiver_signatures", "signature", "proof_revision", "signer_legal_name"),
            (
                "waiver_signature_participants",
                "participant",
                "proof_revision",
                "legal_name",
            ),
            ("waiver_legacy_records", "legacy", "approval_revision", "source_data"),
        ):
            original = connection.execute(
                text(f"SELECT {revision} FROM {table} WHERE id = :{key}"), data
            ).scalar_one()
            assert isinstance(original, UUID)
            replaced = connection.execute(
                text(f"""
                    UPDATE {table} SET {value} = {value}
                    WHERE id = :{key} RETURNING {revision}
                """),
                data,
            ).scalar_one()
            assert isinstance(replaced, UUID) and replaced != original
            supplied = uuid4()
            stamped = connection.execute(
                text(f"""
                    UPDATE {table} SET {revision} = :supplied
                    WHERE id = :{key} RETURNING {revision}
                """),
                {**data, "supplied": supplied},
            ).scalar_one()
            assert isinstance(stamped, UUID) and stamped not in {
                original,
                replaced,
                supplied,
            }
        tx.rollback()
