from app.database.migrations import MIGRATIONS, verify_baseline_implementation


def test_migrations_are_strictly_ordered_and_unique():
    versions = [migration.version for migration in MIGRATIONS]
    assert versions == sorted(set(versions))
    assert versions[0] == 1


def test_registered_migrations_have_names_and_sha256_checksums():
    for migration in MIGRATIONS:
        assert migration.name.strip()
        assert len(migration.checksum) == 64
        int(migration.checksum, 16)
        assert callable(migration.apply)


def test_baseline_migration_is_named_as_immutable_adoption():
    assert MIGRATIONS[0].name == "baseline_existing_control_tower_schema"


def test_legacy_baseline_schema_implementation_is_immutable():
    verify_baseline_implementation()
