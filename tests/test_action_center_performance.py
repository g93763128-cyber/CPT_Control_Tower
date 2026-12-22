from app import legacy


def test_action_center_movement_uses_movement_payload_without_loading_full_records(monkeypatch):
    movement_payload = {
        "available": True,
        "from_date": "2026-12-19",
        "to_date": "2026-12-20",
        "items": [
            {
                "pr_number": "16000001",
                "movement": "No movement",
                "pr_value": 1234,
                "tat_days": 17,
                "current_task_owners": "Owner A",
                "current_storage_locations": "CS-MECH",
            }
        ],
    }
    monkeypatch.setattr(legacy, "movement", lambda *args, **kwargs: movement_payload)

    def records_should_not_be_called(*args, **kwargs):
        raise AssertionError("movement endpoint should not issue a second full records query")

    monkeypatch.setattr(legacy, "records", records_should_not_be_called)

    result = legacy.action_center_movement()

    assert result["weekly_available"] is True
    assert result["stagnant_count"] == 1
    assert result["stagnant"][0]["pr_value"] == 1234
    assert result["stagnant"][0]["tat_days"] == 17
    assert result["stagnant"][0]["task_owners"] == "Owner A"
    assert result["stagnant"][0]["storage_location"] == "CS-MECH"
