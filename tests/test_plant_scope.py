from app.importer.plant_scope import location_for_plant, is_in_scope_plant, is_supply_pr, creator_display

def test_confirmed_plant_scope():
    assert [location_for_plant(x) for x in (1007, 1020, 1021, 9041, 9042)] == ["Dolvi"] * 5
    assert location_for_plant("1029") == "Anjar Gujrat"
    assert location_for_plant("1811") == "Salav"
    assert not is_in_scope_plant("1000")

def test_supply_prefix_and_creator_exception():
    assert is_supply_pr("1600123456")
    assert is_supply_pr("0840123456")
    assert not is_supply_pr("1500123456")
    assert creator_display("-") == "-"
    assert creator_display(None) == "-"
