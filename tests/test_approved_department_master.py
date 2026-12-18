from app.services.department_master import lookup_department, read_master, invalidate_department_cache


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows


class _FakeConn:
    def __init__(self, records):
        self._records = records

    def execute(self, sql, params=()):
        return _FakeResult([
            (r['plant_code'], r['storage_location_code'], r['department'])
            for r in self._records
        ])


def test_approved_master_is_confirmed_and_exact_code_based():
    invalidate_department_cache()
    payload = read_master()
    assert len(payload['records']) == 139
    conn = _FakeConn(payload['records'])
    sample = payload['records'][0]
    assert lookup_department(conn, sample['plant_code'], sample['storage_location_code']) == sample['department']
    assert lookup_department(conn, sample['plant_code'], '999999') == 'Unmapped'
    assert lookup_department(conn, '', sample['storage_location_code']) == 'Unmapped'


def test_department_master_does_not_match_by_name_only():
    invalidate_department_cache()
    payload = read_master()
    conn = _FakeConn(payload['records'])
    sample = payload['records'][0]
    assert lookup_department(conn, sample['plant_code'], sample['storage_location_name']) == 'Unmapped'
