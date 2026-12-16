from app.auth.permissions import Role, normalize_role, can_view_all_data


def test_canonical_role_names_are_the_only_new_vocabulary():
    assert Role.SUPER_ADMIN.value == 'SUPER_ADMIN'
    assert Role.ALL_DEPARTMENT.value == 'ALL_DEPARTMENT'
    assert Role.USER_DEPARTMENT.value == 'USER_DEPARTMENT'


def test_legacy_role_names_normalize_to_canonical_values():
    assert normalize_role('VIEWER') == 'ALL_DEPARTMENT'
    assert normalize_role('DEPARTMENT_USER') == 'USER_DEPARTMENT'


def test_only_all_department_and_super_admin_have_global_data_scope():
    assert can_view_all_data({'role': 'SUPER_ADMIN'})
    assert can_view_all_data({'role': 'ALL_DEPARTMENT'})
    assert not can_view_all_data({'role': 'USER_DEPARTMENT'})
