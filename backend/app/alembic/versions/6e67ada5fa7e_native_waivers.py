"""Add native waiver evidence, scoped staff access, and signing kiosks.

Revision ID: 6e67ada5fa7e
Revises: b7e3f1c9a2d4
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.alembic.utils import add_tenant_table_permissions

revision = "6e67ada5fa7e"
down_revision = "b7e3f1c9a2d4"
branch_labels = None
depends_on = None

_PARENT_KEYS = (
    ("popups", "uq_popups_tenant_id_id", ["tenant_id", "id"]),
    ("attendees", "uq_attendees_tenant_popup_id", ["tenant_id", "popup_id", "id"]),
    ("humans", "uq_humans_tenant_id_id", ["tenant_id", "id"]),
)
_TABLES = (
    "waiver_templates",
    "waiver_template_versions",
    "waiver_signatures",
    "waiver_signature_participants",
    "waiver_legacy_records",
    "waiver_audit_events",
    "waiver_kiosk_sessions",
    "waiver_kiosk_grants",
)
_EMAIL_SCOPE_CK = "ck_email_templates_scope"
_PREVIOUS_EMAIL_TYPES = "'login_code_human'"
_WAIVER_EMAIL_TYPES = "'waiver_signed', 'waiver_reminder'"
_SCOPE = ["tenant_id", "popup_id"]


def _scope_columns(popup_fk: str | None = None) -> tuple:
    columns = (
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("popup_id", sa.Uuid(), nullable=False),
    )
    if popup_fk is None:
        return columns
    return (
        *columns,
        sa.ForeignKeyConstraint(
            _SCOPE, ["popups.tenant_id", "popups.id"], name=popup_fk
        ),
    )


def _scoped_fk(column: str, parent: str, name: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [*_SCOPE, column],
        [f"{parent}.tenant_id", f"{parent}.popup_id", f"{parent}.id"],
        name=name,
    )


def _human_fk(column: str, name: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["tenant_id", column], ["humans.tenant_id", "humans.id"], name=name
    )


def _replace_email_scope(tenant_types: str) -> None:
    op.drop_constraint(_EMAIL_SCOPE_CK, "email_templates", type_="check")
    op.create_check_constraint(
        _EMAIL_SCOPE_CK,
        "email_templates",
        f"(template_type IN ({tenant_types}) "
        "AND popup_id IS NULL AND sales_flow_id IS NULL) "
        f"OR (template_type NOT IN ({tenant_types}) AND popup_id IS NOT NULL)",
    )


def _scope_staff_actors() -> None:
    # A plain FK preserves actor identity. Check scope at the point of capture:
    # unlike humans, platform superadmins legitimately have no tenant_id.
    op.execute("""
        CREATE FUNCTION public.waiver_check_staff_actor() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
        DECLARE
            staff_id uuid;
        BEGIN
            CASE TG_TABLE_NAME
                WHEN 'waiver_template_versions' THEN staff_id := NEW.published_by;
                WHEN 'waiver_signatures' THEN staff_id := NEW.signer_user_id;
                WHEN 'waiver_audit_events' THEN staff_id := NEW.actor_user_id;
            END CASE;
            IF staff_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM public.users u
                WHERE u.id = staff_id AND (
                    u.tenant_id = NEW.tenant_id
                    OR (u.tenant_id IS NULL AND u.role = 'SUPERADMIN')
                )
            ) THEN
                RAISE EXCEPTION USING ERRCODE = '23503',
                    CONSTRAINT = 'waiver_staff_actor_scope',
                    MESSAGE = 'Waiver staff actor is outside the tenant';
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.execute("REVOKE ALL ON FUNCTION public.waiver_check_staff_actor() FROM PUBLIC")
    for table, column in (
        ("waiver_template_versions", "published_by"),
        ("waiver_signatures", "signer_user_id"),
        ("waiver_audit_events", "actor_user_id"),
    ):
        op.execute(f"""
            CREATE TRIGGER waiver_staff_actor_scope
            BEFORE INSERT OR UPDATE OF tenant_id, {column} ON {table}
            FOR EACH ROW EXECUTE FUNCTION public.waiver_check_staff_actor()
        """)


def _tighten_evidence_permissions() -> None:
    for table in (
        "waiver_templates",
        "waiver_template_versions",
        "waiver_signatures",
        "waiver_signature_participants",
        "waiver_legacy_records",
    ):
        op.execute(f"REVOKE INSERT, UPDATE, DELETE ON TABLE {table} FROM tenant_role")
    op.execute("REVOKE UPDATE, DELETE ON TABLE waiver_audit_events FROM tenant_role")
    for table in ("waiver_kiosk_sessions", "waiver_kiosk_grants"):
        op.execute(
            f"REVOKE ALL ON TABLE {table} FROM tenant_role, tenant_viewer_role, PUBLIC"
        )

    # The viewer roster projects only status columns, not full ORM entities.
    for table, columns in (
        ("waiver_signatures", "id, tenant_id, popup_id, version_id, voided_at"),
        (
            "waiver_signature_participants",
            "signature_id, attendee_id, tenant_id, popup_id",
        ),
        (
            "waiver_legacy_records",
            "id, tenant_id, popup_id, matched_attendee_id, status, matched_at, "
            "coverage_verified_at",
        ),
        (
            "waiver_audit_events",
            "event, entity_type, entity_id, tenant_id, popup_id, created_at",
        ),
    ):
        op.execute(f"REVOKE SELECT ON TABLE {table} FROM tenant_viewer_role")
        op.execute(f"GRANT SELECT ({columns}) ON TABLE {table} TO tenant_viewer_role")


def _freeze_attendee_dob() -> None:
    op.add_column("attendees", sa.Column("waiver_authority_dob", sa.Date()))
    op.execute("""
        CREATE FUNCTION public.waiver_parse_dob(value text) RETURNS date
        LANGUAGE plpgsql IMMUTABLE STRICT SET search_path = pg_catalog AS $$
        BEGIN
            IF value ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' THEN
                RETURN make_date(substring(value, 1, 4)::integer,
                                 substring(value, 6, 2)::integer,
                                 substring(value, 9, 2)::integer);
            END IF;
            RETURN NULL;
        EXCEPTION WHEN datetime_field_overflow THEN
            RETURN NULL;
        END $$
    """)
    # Attendees from before native waivers take their initial snapshot here.
    op.execute("""
        UPDATE attendees
        SET waiver_authority_dob = public.waiver_parse_dob(additional_data->>'date_of_birth')
        WHERE additional_data ? 'date_of_birth'
    """)
    op.execute("""
        CREATE FUNCTION public.waiver_freeze_attendee_dob() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                NEW.waiver_authority_dob := public.waiver_parse_dob(NEW.additional_data->>'date_of_birth');
            ELSE
                NEW.waiver_authority_dob := OLD.waiver_authority_dob;
            END IF;
            RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER waiver_freeze_attendee_dob
        BEFORE INSERT OR UPDATE OF additional_data, waiver_authority_dob ON attendees
        FOR EACH ROW EXECUTE FUNCTION public.waiver_freeze_attendee_dob()
    """)


def _install_proof_triggers() -> None:
    op.execute("""
        CREATE FUNCTION public.waiver_stamp_proof_write() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog AS $$
        BEGIN
            IF TG_TABLE_NAME = 'waiver_legacy_records' THEN
                NEW.approval_revision := gen_random_uuid();
            ELSE
                NEW.proof_revision := gen_random_uuid();
            END IF;
            RETURN NEW;
        END $$
    """)
    for table in (
        "waiver_signatures",
        "waiver_signature_participants",
        "waiver_legacy_records",
    ):
        op.execute(f"""
            CREATE TRIGGER waiver_stamp_proof_write BEFORE INSERT OR UPDATE ON {table}
            FOR EACH ROW EXECUTE FUNCTION public.waiver_stamp_proof_write()
        """)
    # Hash exact stored mark text without loading it during proof verification.
    for table, column in (
        ("waiver_signatures", "signature_data"),
        ("waiver_signature_participants", "child_signature_data"),
    ):
        op.execute(f"""
            CREATE FUNCTION public.{table}_hash_mark() RETURNS trigger
            LANGUAGE plpgsql SET search_path = pg_catalog AS $$
            BEGIN
                NEW.mark_storage_sha256 := encode(sha256(convert_to(NEW.{column}, 'UTF8')), 'hex');
                RETURN NEW;
            END $$
        """)
        op.execute(f"""
            CREATE TRIGGER waiver_hash_mark
            BEFORE INSERT OR UPDATE OF {column}, mark_storage_sha256 ON {table}
            FOR EACH ROW EXECUTE FUNCTION public.{table}_hash_mark()
        """)
    op.execute("""
        CREATE FUNCTION public.waiver_freeze_archive() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog AS $$
        BEGIN
            IF OLD.pdf_archive_hmac IS NOT NULL AND
                (OLD.pdf_object_key, OLD.pdf_sha256, OLD.pdf_archive_hmac)
                 IS DISTINCT FROM (NEW.pdf_object_key, NEW.pdf_sha256, NEW.pdf_archive_hmac) THEN
                RAISE EXCEPTION USING ERRCODE = '23514', MESSAGE = 'Waiver archive is immutable';
            END IF;
            IF NEW.pdf_archive_hmac IS NOT NULL AND
                (NEW.pdf_object_key IS NULL OR NEW.pdf_sha256 IS NULL) THEN
                RAISE EXCEPTION USING ERRCODE = '23514', MESSAGE = 'Missing waiver archive metadata';
            END IF;
            RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER waiver_freeze_archive
        BEFORE UPDATE OF pdf_object_key, pdf_sha256, pdf_archive_hmac ON waiver_signatures
        FOR EACH ROW EXECUTE FUNCTION public.waiver_freeze_archive()
    """)
    op.execute("""
        CREATE FUNCTION public.waiver_freeze_void() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog AS $$
        BEGIN
            IF OLD.void_hmac IS NOT NULL AND
                (OLD.voided_at, OLD.void_reason, OLD.void_hmac, OLD.void_key_id, OLD.void_actor_user_id)
                IS DISTINCT FROM
                (NEW.voided_at, NEW.void_reason, NEW.void_hmac, NEW.void_key_id, NEW.void_actor_user_id) THEN
                RAISE EXCEPTION USING ERRCODE = '23514', MESSAGE = 'Sealed waiver void is immutable';
            END IF;
            RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER waiver_freeze_void
        BEFORE UPDATE OF voided_at, void_reason, void_hmac, void_key_id, void_actor_user_id
        ON waiver_signatures FOR EACH ROW EXECUTE FUNCTION public.waiver_freeze_void()
    """)


def _create_kiosk_tables() -> None:
    op.create_table(
        "waiver_kiosk_sessions",
        *_scope_columns(),
        sa.ForeignKeyConstraint(
            _SCOPE,
            ["popups.tenant_id", "popups.id"],
            name="fk_waiver_kiosk_session_popup",
            ondelete="CASCADE",
        ),
        sa.Column(
            "issuer_user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False
        ),
        sa.Column("token_digest", sa.String(64), nullable=False, unique=True),
        sa.Column("pin_salt", sa.String(32), nullable=False),
        sa.Column("pin_digest", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("unlocked_until", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("failed_pin_attempts", sa.Integer(), nullable=False),
        sa.Column("lookup_window_until", sa.DateTime(timezone=True)),
        sa.Column("lookup_count", sa.Integer(), nullable=False),
        sa.UniqueConstraint(*_SCOPE, "id", name="uq_waiver_kiosk_session_scope"),
    )
    op.create_index(
        "ix_waiver_kiosk_session_expiry",
        "waiver_kiosk_sessions",
        [*_SCOPE, "issuer_user_id", "expires_at"],
    )
    op.create_table(
        "waiver_kiosk_grants",
        *_scope_columns(),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("attendee_id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("content_sha256", sa.String(64), nullable=False),
        sa.Column("token_digest", sa.String(64), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True)),
        sa.Column(
            "failed_dob_attempts", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.CheckConstraint(
            "failed_dob_attempts BETWEEN 0 AND 3",
            name="ck_waiver_kiosk_grant_failed_dob_attempts",
        ),
        sa.UniqueConstraint("session_id", name="uq_waiver_kiosk_grant_session"),
        sa.ForeignKeyConstraint(
            [*_SCOPE, "session_id"],
            [f"waiver_kiosk_sessions.{c}" for c in (*_SCOPE, "id")],
            name="fk_waiver_kiosk_grant_session",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            [*_SCOPE, "attendee_id"],
            [f"attendees.{c}" for c in (*_SCOPE, "id")],
            name="fk_waiver_kiosk_grant_attendee",
            ondelete="CASCADE",
        ),
        _scoped_fk(
            "version_id", "waiver_template_versions", "fk_waiver_kiosk_grant_version"
        ),
    )


def upgrade() -> None:
    op.add_column(
        "popups",
        sa.Column(
            "waivers_enabled", sa.Boolean(), nullable=False, server_default="false"
        ),
    )
    _replace_email_scope(f"{_PREVIOUS_EMAIL_TYPES}, {_WAIVER_EMAIL_TYPES}")
    for table, name, columns in _PARENT_KEYS:
        op.create_unique_constraint(name, table, columns)
    _freeze_attendee_dob()

    op.create_table(
        "waiver_templates",
        *_scope_columns("fk_waiver_template_popup"),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("draft_content", postgresql.JSONB(), nullable=False),
        sa.Column("majority_age", sa.Integer(), nullable=False, server_default="18"),
        sa.Column(
            "require_child_signature",
            sa.Boolean(),
            nullable=False,
            server_default="false",
        ),
        sa.Column(
            "photo_consent_enabled",
            sa.Boolean(),
            nullable=False,
            server_default="false",
        ),
        sa.UniqueConstraint(*_SCOPE, name="uq_waiver_template_popup"),
        sa.UniqueConstraint(*_SCOPE, "id", name="uq_waiver_template_scope"),
    )
    op.create_table(
        "waiver_template_versions",
        *_scope_columns("fk_waiver_version_popup"),
        _scoped_fk("template_id", "waiver_templates", "fk_waiver_version_template"),
        sa.Column("template_id", sa.Uuid(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("content", postgresql.JSONB(), nullable=False),
        sa.Column("content_sha256", sa.String(64), nullable=False),
        sa.Column("published_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "requires_resign", sa.Boolean(), nullable=False, server_default="false"
        ),
        sa.Column("publication_hmac", sa.String(64), nullable=False),
        sa.Column("publication_key_id", sa.String(128), nullable=False),
        sa.UniqueConstraint(*_SCOPE, "id", name="uq_waiver_version_scope"),
        sa.UniqueConstraint(
            "template_id", "version_number", name="uq_waiver_version_number"
        ),
    )
    op.create_table(
        "waiver_signatures",
        *_scope_columns("fk_waiver_signature_popup"),
        _scoped_fk(
            "version_id", "waiver_template_versions", "fk_waiver_signature_version"
        ),
        _human_fk("signer_human_id", "fk_waiver_signature_human"),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("content_sha256", sa.String(64), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("signer_human_id", sa.Uuid()),
        sa.Column("signer_user_id", sa.Uuid(), sa.ForeignKey("users.id")),
        sa.Column("signer_legal_name", sa.String(), nullable=False),
        sa.Column("signer_email", sa.String()),
        sa.Column("guardian_name", sa.String()),
        sa.Column("guardian_phone", sa.String()),
        sa.Column(
            "guardian_attestation", sa.Boolean(), nullable=False, server_default="false"
        ),
        sa.Column("esign_consent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("acknowledgments", postgresql.JSONB(), nullable=False),
        sa.Column("ip", sa.String()),
        sa.Column("user_agent", sa.Text()),
        sa.Column("signature_kind", sa.String(), nullable=False),
        sa.Column("signature_data", sa.Text(), nullable=False),
        sa.Column("signature_sha256", sa.String(64), nullable=False),
        sa.Column("record_digest", sa.String(64), nullable=False),
        sa.Column("record_hmac", sa.String(64), nullable=False),
        sa.Column("hmac_key_id", sa.String(), nullable=False),
        sa.Column("sealed_attendee_ids", postgresql.ARRAY(sa.Uuid()), nullable=False),
        sa.Column("membership_hmac", sa.String(64), nullable=False),
        sa.Column("mark_storage_sha256", sa.String(64), nullable=False),
        sa.Column("submission_sha256", sa.String(64), nullable=False),
        sa.Column("proof_revision", sa.Uuid(), nullable=False),
        sa.Column("pdf_object_key", sa.String()),
        sa.Column("pdf_sha256", sa.String(64)),
        sa.Column("pdf_archive_hmac", sa.String(64)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("voided_at", sa.DateTime(timezone=True)),
        sa.Column("void_reason", sa.Text()),
        sa.Column("void_hmac", sa.String(64)),
        sa.Column("void_key_id", sa.String(128)),
        sa.Column("void_actor_user_id", sa.Uuid()),
        sa.UniqueConstraint(*_SCOPE, "id", name="uq_waiver_signature_scope"),
    )
    op.create_index(
        "ix_waiver_signature_version", "waiver_signatures", [*_SCOPE, "version_id"]
    )
    op.create_index(
        "uq_waiver_submission",
        "waiver_signatures",
        ["tenant_id", "submission_sha256"],
        unique=True,
        postgresql_where=sa.text("void_hmac IS NULL"),
    )
    op.create_index(
        "ix_waiver_sealed_members",
        "waiver_signatures",
        ["sealed_attendee_ids"],
        postgresql_using="gin",
    )
    op.create_table(
        "waiver_signature_participants",
        *_scope_columns("fk_waiver_participant_popup"),
        _scoped_fk(
            "signature_id", "waiver_signatures", "fk_waiver_participant_signature"
        ),
        _scoped_fk("attendee_id", "attendees", "fk_waiver_participant_attendee"),
        sa.Column("signature_id", sa.Uuid(), nullable=False),
        sa.Column("attendee_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(), nullable=False),
        sa.Column("legal_name", sa.String(), nullable=False),
        sa.Column("date_of_birth", sa.Date(), nullable=False),
        sa.Column("age_at_signing", sa.Integer(), nullable=False),
        sa.Column("photo_consent", sa.Boolean()),
        sa.Column("child_signature_kind", sa.String()),
        sa.Column("child_signature_data", sa.Text()),
        sa.Column("child_signature_sha256", sa.String(64)),
        sa.Column("mark_storage_sha256", sa.String(64)),
        sa.Column("proof_revision", sa.Uuid(), nullable=False),
        sa.UniqueConstraint(
            "signature_id", "attendee_id", name="uq_waiver_signature_attendee"
        ),
    )
    op.create_index(
        "ix_waiver_participant_attendee",
        "waiver_signature_participants",
        [*_SCOPE, "attendee_id"],
    )
    op.create_table(
        "waiver_legacy_records",
        *_scope_columns("fk_waiver_legacy_popup"),
        _scoped_fk("matched_attendee_id", "attendees", "fk_waiver_legacy_attendee"),
        sa.Column("source_waiver_id", sa.String(), nullable=False),
        sa.Column("participant_key", sa.String(64), nullable=False),
        sa.Column("source_data", postgresql.JSONB(), nullable=False),
        sa.Column("proposals", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("matched_attendee_id", sa.Uuid()),
        sa.Column("original_pdf_object_key", sa.String()),
        sa.Column("original_pdf_sha256", sa.String(64)),
        sa.Column("status", sa.String(), nullable=False, server_default="legacy"),
        sa.Column("matched_at", sa.DateTime(timezone=True)),
        sa.Column("coverage_verified_at", sa.DateTime(timezone=True)),
        sa.Column("coverage_hmac", sa.String(64)),
        sa.Column("coverage_hmac_key_id", sa.String(128)),
        sa.Column("coverage_approver_user_id", sa.Uuid()),
        sa.Column("coverage_resign_cutoff", sa.DateTime(timezone=True)),
        sa.Column("archive_hmac", sa.String(64)),
        sa.Column("archive_hmac_key_id", sa.String()),
        sa.Column("approval_revision", sa.Uuid(), nullable=False),
        sa.UniqueConstraint(
            *_SCOPE,
            "source_waiver_id",
            "participant_key",
            name="uq_waiver_legacy_source_participant",
        ),
    )
    op.create_index(
        "ix_waiver_legacy_attendee",
        "waiver_legacy_records",
        [*_SCOPE, "matched_attendee_id"],
    )
    op.create_table(
        "waiver_audit_events",
        *_scope_columns("fk_waiver_audit_popup"),
        _human_fk("actor_human_id", "fk_waiver_audit_human"),
        sa.Column("entity_type", sa.String(), nullable=False),
        sa.Column("entity_id", sa.Uuid(), nullable=False),
        sa.Column("event", sa.String(), nullable=False),
        sa.Column("actor_human_id", sa.Uuid()),
        sa.Column("actor_user_id", sa.Uuid(), sa.ForeignKey("users.id")),
        sa.Column("ip", sa.String()),
        sa.Column("event_metadata", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "ix_waiver_audit_event_entity",
        "waiver_audit_events",
        [*_SCOPE, "event", "entity_id", "created_at"],
    )

    _create_kiosk_tables()
    _install_proof_triggers()
    _scope_staff_actors()
    for table in _TABLES:
        add_tenant_table_permissions(table)
    _tighten_evidence_permissions()


def downgrade() -> None:
    tables = ", ".join((*_TABLES, "email_templates", "popups", "attendees"))
    op.execute(f"LOCK TABLE {tables} IN ACCESS EXCLUSIVE MODE")
    populated = " OR ".join(f"EXISTS (SELECT 1 FROM {table})" for table in _TABLES)
    op.execute(f"""
        DO $$
        BEGIN
            IF {populated} THEN
                RAISE EXCEPTION 'Cannot downgrade native waivers: waiver records exist. Use a forward fix or a coordinated restore.';
            END IF;
            IF EXISTS (
                SELECT 1 FROM email_templates WHERE template_type IN ({_WAIVER_EMAIL_TYPES})
            ) THEN
                RAISE EXCEPTION 'Cannot downgrade native waivers: waiver email overrides exist. Use a forward fix or a coordinated restore.';
            END IF;
            IF EXISTS (SELECT 1 FROM popups WHERE waivers_enabled) THEN
                RAISE EXCEPTION 'Cannot downgrade native waivers: popups have waivers enabled. Use a forward fix or a coordinated restore.';
            END IF;
            IF EXISTS (
                SELECT 1 FROM attendees
                WHERE waiver_authority_dob IS DISTINCT FROM
                      public.waiver_parse_dob(additional_data->>'date_of_birth')
            ) THEN
                RAISE EXCEPTION 'Cannot downgrade native waivers: re-upgrading would change frozen attendee dates of birth. Use a forward fix or a coordinated restore.';
            END IF;
        END $$
    """)
    for table in reversed(_TABLES):
        op.drop_table(table)
    op.execute("DROP TRIGGER waiver_freeze_attendee_dob ON attendees")
    for function in (
        "waiver_check_staff_actor()",
        "waiver_stamp_proof_write()",
        "waiver_signatures_hash_mark()",
        "waiver_signature_participants_hash_mark()",
        "waiver_freeze_archive()",
        "waiver_freeze_void()",
        "waiver_freeze_attendee_dob()",
        "waiver_parse_dob(text)",
    ):
        op.execute(f"DROP FUNCTION public.{function}")
    op.drop_column("attendees", "waiver_authority_dob")
    for table, name, _ in reversed(_PARENT_KEYS):
        op.drop_constraint(name, table, type_="unique")
    _replace_email_scope(_PREVIOUS_EMAIL_TYPES)
    op.drop_column("popups", "waivers_enabled")
