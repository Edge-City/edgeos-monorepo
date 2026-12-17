from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import inspect

from app.alembic.versions import d6ca84f1b923_human_consent as migration
from app.alembic.versions import f7b3e08c51a4_updates_opt_in_email as email_migration


def test_opt_in_email_round_trip(test_engine):
    with test_engine.connect() as connection:
        sql = connection.exec_driver_sql
        sql("CREATE SCHEMA email_test")
        sql("SET LOCAL search_path TO email_test")
        sql("CREATE TABLE humans (email text, updates_opt_in text)")
        sql("INSERT INTO humans VALUES ('legacy@example.com', 'yes')")
        with Operations.context(MigrationContext.configure(connection)):
            email_migration.upgrade()
            assert sql("SELECT updates_opt_in_email FROM humans").scalar_one() is None
            email_migration.downgrade()
            assert sql("SELECT * FROM humans").one() == ("legacy@example.com", "yes")
            email_migration.upgrade()
            sql("UPDATE humans SET updates_opt_in_email = 'new@example.com'")
            assert sql("SELECT updates_opt_in_email FROM humans").scalar_one() == (
                "new@example.com"
            )


def test_human_consent_round_trip(test_engine):
    # Isolate DDL from the session-scoped API fixtures, including the enum type.
    with test_engine.connect() as connection:
        sql = connection.exec_driver_sql
        sql("CREATE SCHEMA consent_test")
        sql("SET LOCAL search_path TO consent_test")
        sql("CREATE TABLE humans (id integer PRIMARY KEY)")
        sql("CREATE TABLE tenants (id integer PRIMARY KEY)")
        sql("INSERT INTO humans VALUES (1)")
        sql("INSERT INTO tenants VALUES (1)")
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            assert sql("SELECT updates_opt_in FROM humans").scalar_one() == "not_asked"
            assert sql("SELECT consent_terms_version FROM tenants").scalar_one() is None
            for table in ("humans", "tenants"):
                columns = inspect(connection).get_columns(table, schema="consent_test")
                assert all(c["nullable"] for c in columns if c["name"] != "id")
            migration.downgrade()
            for table in ("humans", "tenants"):
                assert sql(f"SELECT * FROM {table}").one() == (1,)
            migration.upgrade()
            sql("UPDATE humans SET updates_opt_in = 'yes'")
            assert sql("SELECT updates_opt_in FROM humans").scalar_one() == "yes"
