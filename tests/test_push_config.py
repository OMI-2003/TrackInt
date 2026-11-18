"""Push notifications (step 9C, approved by Omar 17 Nov 2026): settings."""

from cheqworld.config import Settings


def test_push_settings_defaults():
    s = Settings(_env_file=None)
    assert s.fcm_enabled is False
    assert s.firebase_project_id == ""
    assert s.push_send_mock is False
    assert s.push_strategy == "per_device"
    assert str(s.firebase_credentials_path).endswith("secrets/firebase-service-account.json")
    assert s.firebase_credentials_path.parent.parent == s.local_tools_dir


def test_sources_register_fcm_implemented(registry):
    fcm = registry["fcm"]
    assert fcm.implemented is True
    assert "Local-Tools/secrets" in fcm.pending
