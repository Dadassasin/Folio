# Автоматизированные проверки локальной конфигурации и регрессий.
"""Регрессионные проверки локальной настройки без учётных данных и сетевых вызовов."""
import pytest
from api_autodoc.config import Config, ROOT

@pytest.mark.parametrize("key", ["x", "invalid key", "  "])
def test_reject_invalid_ai_key(key):
    with pytest.raises(ValueError, match="YANDEX_API_KEY") as exc:
        Config(yandex_id_enabled=False,access_code_enabled=True,ai_api_key=key, ai_folder_id="folder").validate()
    if len(key) > 2 and key.strip():
        assert key not in str(exc.value)

def test_local_dependencies_include_ai_sdk():
    assert any(line.startswith("openai>=") for line in (ROOT / "requirements-local.txt").read_text(encoding="utf-8").splitlines())
