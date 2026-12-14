from app.services.supply_rules import classify_supply_pr, creator_value
from app.importer.creator_discovery import discover_creators

def test_confirmed_supply_plant_prefix_rules():
    for code in ('1007','1020','1021','9041','9042','1029','1811'):
        assert classify_supply_pr('160123456', code)['is_supply']
        assert classify_supply_pr('084123456', code)['is_supply']
    assert not classify_supply_pr('150123456','1007')['is_supply']
    assert not classify_supply_pr('160123456','9999')['is_supply']

def test_missing_creator_is_retained_as_dash():
    assert creator_value(None) == '-'
    assert creator_value('  ') == '-'

def test_creator_discovery_is_not_plant_or_department_assignment():
    rows = [
        {'pr_number':'1601','plant':'1007','pr_creator_name':'A'},
        {'pr_number':'0841','plant':'1811','pr_creator_name':'B'},
        {'pr_number':'1602','plant':'1029','pr_creator_name':'-'},
        {'pr_number':'1501','plant':'1007','pr_creator_name':'Not Supply'},
    ]
    assert discover_creators(rows) == ['-','A','B']
